"""Local resource monitoring used to bound concurrency and local model choice.

Metrics are best-effort. When a metric cannot be measured it is reported as
``None`` rather than guessed, and GPU detection is explicitly optional.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

try:  # psutil is a declared dependency, but degrade gracefully if missing.
    import psutil  # type: ignore
except Exception:  # noqa: BLE001
    psutil = None  # type: ignore


@dataclass
class ResourceSnapshot:
    cpu_percent: float | None = None
    cpu_count: int | None = None
    ram_total_mb: float | None = None
    ram_available_mb: float | None = None
    disk_free_mb: float | None = None
    gpu_available: bool = False
    gpu_name: str | None = None
    gpu_memory_mb: float | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def ram_used_percent(self) -> float | None:
        if self.ram_total_mb and self.ram_available_mb is not None:
            used = self.ram_total_mb - self.ram_available_mb
            return round(used / self.ram_total_mb * 100, 1)
        return None


class ResourceMonitor:
    def snapshot(self, path: Path | None = None) -> ResourceSnapshot:
        snap = ResourceSnapshot()
        if psutil is None:
            snap.notes.append("psutil is not installed; CPU/RAM metrics are unavailable.")
            return snap
        try:
            snap.cpu_percent = psutil.cpu_percent(interval=0.1)
            snap.cpu_count = psutil.cpu_count(logical=True)
            vm = psutil.virtual_memory()
            snap.ram_total_mb = round(vm.total / 1_048_576, 1)
            snap.ram_available_mb = round(vm.available / 1_048_576, 1)
        except Exception as exc:  # noqa: BLE001
            snap.notes.append(f"CPU/RAM sampling failed: {exc}")
        try:
            usage = shutil.disk_usage(str(path or Path.home()))
            snap.disk_free_mb = round(usage.free / 1_048_576, 1)
        except OSError as exc:
            snap.notes.append(f"Disk usage unavailable: {exc}")
        _detect_gpu(snap)
        return snap

    def profile(self, snap: ResourceSnapshot | None = None) -> str:
        """Classify the machine into low / balanced / performance."""
        snap = snap or self.snapshot()
        total = snap.ram_total_mb
        cores = snap.cpu_count or 1
        if total is None:
            return "balanced"
        if total < 8192 or cores <= 2:
            return "low"
        if total >= 32768 and cores >= 8:
            return "performance"
        return "balanced"

    def recommended_concurrency(self, snap: ResourceSnapshot | None = None, *, configured: int = 2) -> int:
        """Clamp the configured agent concurrency to what the machine can bear."""
        snap = snap or self.snapshot()
        profile = self.profile(snap)
        ceiling = {"low": 1, "balanced": 3, "performance": 6}.get(profile, 2)
        return max(1, min(configured, ceiling))


def _detect_gpu(snap: ResourceSnapshot) -> None:
    """Best-effort GPU detection. Absence is normal and not an error."""
    try:
        import subprocess

        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if result.returncode == 0 and result.stdout.strip():
            first = result.stdout.strip().splitlines()[0]
            name, _, mem = first.partition(",")
            snap.gpu_available = True
            snap.gpu_name = name.strip()
            try:
                snap.gpu_memory_mb = float(mem.strip())
            except ValueError:
                pass
            return
    except Exception:  # noqa: BLE001
        pass
    snap.notes.append("No CUDA GPU detected (this is normal for many machines).")
