"""Independent verification engine.

Determines whether results are real by running concrete checks (file existence,
build commands, tests, git diff inspection). Never presents skipped checks as
passed and never fabricates output.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from nexus.core.db import Database
from nexus.core.logging_setup import get_logger
from nexus.shared.schemas import VerificationRecord
from nexus.shared.types import VerificationStatus

log = get_logger("verification")


class VerificationEngine:
    def __init__(self, *, db: Database | None = None, task_id: str | None = None) -> None:
        self.db = db
        self.task_id = task_id
        self.records: list[VerificationRecord] = []

    # -- checks ----------------------------------------------------------- #
    def check_file_exists(self, path: str | Path, *, min_bytes: int = 1) -> VerificationRecord:
        p = Path(path)
        if not p.exists():
            return self._add(
                "file_exists", f"stat {p}", VerificationStatus.FAILED,
                output="", failure_reason=f"File does not exist: {p}",
            )
        size = p.stat().st_size
        if p.is_file() and size < min_bytes:
            return self._add(
                "file_exists", f"stat {p}", VerificationStatus.FAILED,
                failure_reason=f"File exists but is smaller than {min_bytes} bytes (size={size}).",
            )
        return self._add("file_exists", f"stat {p}", VerificationStatus.PASSED, output=f"{size} bytes")

    def check_file_contains(self, path: str | Path, needle: str) -> VerificationRecord:
        p = Path(path)
        if not p.exists():
            return self._add(
                "file_contains", f"read {p}", VerificationStatus.FAILED,
                failure_reason=f"File does not exist: {p}",
            )
        text = p.read_text(encoding="utf-8", errors="ignore")
        if needle in text:
            return self._add("file_contains", f"read {p}", VerificationStatus.PASSED)
        return self._add(
            "file_contains", f"read {p}", VerificationStatus.FAILED,
            failure_reason=f"Expected content not found in {p}.",
        )

    async def run_command(
        self, name: str, command: str, *, cwd: str | Path | None = None, timeout: float = 300.0
    ) -> VerificationRecord:
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=str(cwd) if cwd else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            return self._add(name, command, VerificationStatus.FAILED, failure_reason=str(exc))
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return self._add(name, command, VerificationStatus.FAILED, failure_reason=f"Timed out after {timeout}s")
        output = stdout.decode("utf-8", errors="replace")
        status = VerificationStatus.PASSED if proc.returncode == 0 else VerificationStatus.FAILED
        return self._add(
            name, command, status, output=output[-4000:],
            failure_reason=None if proc.returncode == 0 else f"Exit code {proc.returncode}",
        )

    def mark_not_verified(self, name: str, reason: str) -> VerificationRecord:
        return self._add(name, "n/a", VerificationStatus.NOT_VERIFIED, failure_reason=reason)

    # -- bookkeeping ------------------------------------------------------ #
    def _add(
        self,
        check_name: str,
        method: str,
        status: VerificationStatus,
        *,
        output: str = "",
        failure_reason: str | None = None,
    ) -> VerificationRecord:
        record = VerificationRecord(
            check_name=check_name, method=method, status=status.value,
            output=output, failure_reason=failure_reason,
        )
        self.records.append(record)
        if self.db:
            self.db.execute(
                """INSERT INTO verification_results
                   (task_id, check_name, method, status, output, failure_reason, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (self.task_id, check_name, method, status.value, output[:4000], failure_reason,
                 datetime.now(timezone.utc).isoformat()),
            )
        return record

    def summarize(self) -> dict:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.status] = counts.get(record.status, 0) + 1
        return {
            "total": len(self.records),
            "passed": counts.get(VerificationStatus.PASSED.value, 0),
            "failed": counts.get(VerificationStatus.FAILED.value, 0),
            "skipped": counts.get(VerificationStatus.SKIPPED.value, 0),
            "not_verified": counts.get(VerificationStatus.NOT_VERIFIED.value, 0),
            "details": [r.model_dump(mode="json") for r in self.records],
        }
