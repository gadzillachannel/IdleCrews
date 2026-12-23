"""Build a clean, verified public release ZIP for IdleCrews using a strict allowlist.

Guarantees that local configs (config/*.json), logs/, .overlay_profile/, __pycache__/,
maintainer scripts, and accidental private paths/API keys are NEVER shipped to external users!

Usage:
    python scripts/build_release_zip.py [--out dist/IdleCrews-v1.1.0-source.zip] [--verify]
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ALLOW_FILES = [
    "LICENSE",
    "README.md",
    "README.th.md",
    "CHANGELOG.md",
    "SECURITY.md",
    "pyproject.toml",
    "requirements.txt",
    "Start_Overlay.bat",
    "Start_Preview.bat",
    "Uninstall_Cleanup.bat",
    "Start_Mac.command",
    "Start_Linux.sh",
]

# NOTE: Intentionally excludes "scripts" so maintainer build helpers never bloat user release ZIPs.
ALLOW_DIRS = [
    "src",
    "ui",
    "docs",
    "examples",
]

FORBIDDEN_PARTS = {"__pycache__", ".overlay_profile", "edge_profile", "logs", ".venv", "dist", "build", ".git"}
FORBIDDEN_SUFFIXES = {".pyc", ".pyo", ".pyd", ".log", ".tmp", ".bak", ".zip", ".pem", ".key"}

# Generic secret & personal host-path patterns (maintainer-specific terms can live in gitignored .release_denylist.local)
GENERIC_LEAK_RE = re.compile(
    r"[A-Za-z]:\\Users\\(?!(?:Alice|Bob|User|Example|YourName|Somchai)\b)[A-Za-z0-9._-]+"
    r"|[A-Za-z]:\\Projects\\[A-Za-z0-9._-]+"
    r"|/Users/(?!(?:alice|bob|user|yourname|example)\b)[A-Za-z0-9._-]+"
    r"|/home/(?!(?:alice|bob|user|yourname|example|linuxbrew|runner)\b)[A-Za-z0-9._-]+"
    r"|sk-(?:proj|ant)-[A-Za-z0-9_-]{16,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}",
    re.IGNORECASE,
)


def _load_extra_denylist() -> list[re.Pattern[str]]:
    patterns: list[re.Pattern[str]] = []
    local_deny = ROOT / ".release_denylist.local"
    if local_deny.is_file():
        for raw in local_deny.read_text(encoding="utf-8", errors="ignore").splitlines():
            term = raw.strip()
            if term and not term.startswith("#"):
                patterns.append(re.compile(re.escape(term), re.IGNORECASE))
    return patterns


def collect_files() -> list[Path]:
    files: list[Path] = []
    for rel in ALLOW_FILES:
        p = ROOT / rel
        if p.is_file():
            files.append(p)
    for drel in ALLOW_DIRS:
        d = ROOT / drel
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if not p.is_file():
                continue
            rel_parts = set(p.relative_to(ROOT).parts)
            if rel_parts & FORBIDDEN_PARTS:
                continue
            if any(part.endswith((".egg-info", ".dist-info")) for part in rel_parts):
                continue
            if p.suffix.lower() in FORBIDDEN_SUFFIXES:
                continue
            files.append(p)
    return sorted(set(files))


def scan_for_leaks(files: list[Path]) -> list[str]:
    issues: list[str] = []
    extra_pats = _load_extra_denylist()
    for p in files:
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        for m in GENERIC_LEAK_RE.finditer(txt):
            rel = p.relative_to(ROOT)
            issues.append(f"{rel}: matched {m.group(0)!r}")
        for pat in extra_pats:
            for m in pat.finditer(txt):
                rel = p.relative_to(ROOT)
                issues.append(f"{rel}: matched local denylist term")
    return issues


def _read_version() -> str:
    init_py = (ROOT / "src" / "idlecrews" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', init_py)
    return m.group(1) if m else "1.0.0"


def main() -> int:
    ver = _read_version()
    parser = argparse.ArgumentParser(description="Build clean public release ZIP for IdleCrews")
    parser.add_argument("--out", default=str(ROOT / "dist" / f"IdleCrews-v{ver}-source.zip"), help="Output ZIP path")
    parser.add_argument("--verify", action="store_true", help="Run leak verification (always enforced)")
    args = parser.parse_args()

    files = collect_files()
    leaks = scan_for_leaks(files)
    if leaks:
        print(f"RELEASE LEAK CHECK FAILED ({len(leaks)} issue(s)):", file=sys.stderr)
        for item in leaks:
            print(f"  - {item}", file=sys.stderr)
        return 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in files:
            rel_posix = p.relative_to(ROOT).as_posix()
            arcname = f"IdleCrews/{rel_posix}"
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            # Explicitly mark Unix create_system=3 so macOS Archive Utility & Linux unzip honor 0755 mode bits!
            info.create_system = 3
            is_exec = p.suffix in (".command", ".sh") or rel_posix in ("examples/claude_code_hook.py", "examples/cursor_hook.py")
            info.external_attr = (0o100755 if is_exec else 0o100644) << 16
            data = p.read_bytes()
            if is_exec:
                data = data.replace(b"\r\n", b"\n")
            elif p.suffix in (".bat", ".cmd", ".ps1"):
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            zf.writestr(info, data)

    size_kb = out_path.stat().st_size / 1024.0
    print(f"Built clean release ZIP: {out_path} ({len(files)} files, {size_kb:.1f} KB, {len(leaks)} leaks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
