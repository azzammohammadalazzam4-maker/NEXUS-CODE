"""Project intelligence: detect languages, frameworks and structure.

This is a lightweight, real analyzer (heuristics over the filesystem). It never
reads secrets and respects common ignore directories.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

_IGNORE = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache", ".pytest_cache", ".idea", ".vscode"}

_EXTENSIONS = {
    ".py": "Python",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".jsx": "JavaScript",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".rb": "Ruby",
    ".php": "PHP",
    ".cs": "C#",
    ".c": "C",
    ".cpp": "C++",
    ".swift": "Swift",
    ".kt": "Kotlin",
}

_MANIFESTS = {
    "pyproject.toml": "Python (pyproject)",
    "requirements.txt": "Python (pip)",
    "setup.py": "Python (setuptools)",
    "package.json": "Node.js",
    "Cargo.toml": "Rust (Cargo)",
    "go.mod": "Go modules",
    "pom.xml": "Java (Maven)",
    "build.gradle": "Java (Gradle)",
    "composer.json": "PHP (Composer)",
    "Gemfile": "Ruby (Bundler)",
}

_FRAMEWORK_HINTS = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "svelte": "Svelte",
    "tauri": "Tauri",
    "express": "Express",
    "pytest": "pytest",
}


@dataclass
class ProjectInfo:
    root: str
    languages: dict[str, int] = field(default_factory=dict)
    frameworks: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    entry_points: list[str] = field(default_factory=list)
    test_dirs: list[str] = field(default_factory=list)
    file_count: int = 0
    truncated: bool = False

    def summary(self) -> str:
        langs = ", ".join(f"{k} ({v})" for k, v in sorted(self.languages.items(), key=lambda x: -x[1])) or "unknown"
        return (
            f"Root: {self.root}\n"
            f"Languages: {langs}\n"
            f"Frameworks: {', '.join(self.frameworks) or 'none detected'}\n"
            f"Manifests: {', '.join(self.manifests) or 'none'}\n"
            f"Entry points: {', '.join(self.entry_points) or 'none detected'}\n"
            f"Test directories: {', '.join(self.test_dirs) or 'none detected'}\n"
            f"Files scanned: {self.file_count}"
        )


class ProjectAnalyzer:
    def analyze(self, root: str | Path, *, max_files: int = 5000) -> ProjectInfo:
        base = Path(root).resolve()
        info = ProjectInfo(root=str(base))
        if not base.exists():
            return info

        count = 0
        for path in base.rglob("*"):
            if count >= max_files:
                info.truncated = True
                break
            if any(part in _IGNORE for part in path.parts):
                continue
            if path.is_dir():
                if path.name in {"tests", "test", "__tests__", "spec"}:
                    rel = str(path.relative_to(base))
                    if rel not in info.test_dirs:
                        info.test_dirs.append(rel)
                continue
            count += 1
            ext = path.suffix.lower()
            if ext in _EXTENSIONS:
                lang = _EXTENSIONS[ext]
                info.languages[lang] = info.languages.get(lang, 0) + 1
            if path.name in _MANIFESTS:
                info.manifests.append(str(path.relative_to(base)))
                self._scan_manifest(path, info)
            if path.name in {"main.py", "app.py", "index.ts", "index.js", "main.ts", "manage.py", "main.rs", "main.go"}:
                rel = str(path.relative_to(base))
                if rel not in info.entry_points:
                    info.entry_points.append(rel)

        info.file_count = count
        return info

    def _scan_manifest(self, path: Path, info: ProjectInfo) -> None:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            return
        for hint, name in _FRAMEWORK_HINTS.items():
            if hint in text and name not in info.frameworks:
                info.frameworks.append(name)
        if path.name == "package.json":
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                for hint, name in _FRAMEWORK_HINTS.items():
                    if any(hint in d for d in deps) and name not in info.frameworks:
                        info.frameworks.append(name)
            except (json.JSONDecodeError, OSError, AttributeError):
                pass
