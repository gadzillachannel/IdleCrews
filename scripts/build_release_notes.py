# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate structured GitHub Release Notes from CHANGELOG.md + Quick Download table.

Usage:
    python scripts/build_release_notes.py --version 1.1.0 --out release_notes.md
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]


def normalize_version(raw: str) -> str:
    v = (raw or "").strip()
    if v.lower().startswith("v") and len(v) > 1 and v[1].isdigit():
        v = v[1:]
    return v


def extract_changelog_section(changelog_text: str, version: str) -> Optional[str]:
    """Extract the exact `## [<version>]` body from CHANGELOG.md (returns None if absent/empty)."""
    ver = normalize_version(version)
    if not ver or not changelog_text:
        return None
    header_re = re.compile(
        rf"^##\s+\[{re.escape(ver)}\](?:\s*[-–—].*)?\s*$",
        re.MULTILINE,
    )
    m = header_re.search(changelog_text)
    if not m:
        return None
    start = m.end()
    next_hdr = re.search(r"^##\s+\[", changelog_text[start:], re.MULTILINE)
    body = changelog_text[start : start + next_hdr.start()] if next_hdr else changelog_text[start:]
    cleaned = body.strip()
    return cleaned if cleaned else None


def build_release_notes(
    version: str,
    changelog_text: str,
    repo: str = "gadzillachannel/IdleCrews",
) -> str:
    """Compose a complete GitHub Release body with Quick Download guidance + CHANGELOG highlights."""
    ver = normalize_version(version)
    if not ver:
        raise ValueError("version must not be empty")
    repo_slug = (repo or "gadzillachannel/IdleCrews").strip().strip("/")
    demo_url = "https://gadzillachannel.github.io/IdleCrews/"
    changelog_url = f"https://github.com/{repo_slug}/blob/v{ver}/CHANGELOG.md"

    lines = [
        f"> **Try Live in Browser (No Download):** [{demo_url}]({demo_url}) &nbsp;·&nbsp; **0 AI Tokens · Open-Source GPL-3.0**",
        "",
        "## Quick Download",
        "",
        "| Platform | Recommended Install | Notes |",
        "| --- | --- | --- |",
        f"| **Windows (1-Click Installer)** | `IdleCrews-v{ver}-windows-setup.exe` | Zero Python, per-user install (no Admin UAC), adds `IdleCrews.exe` to User `PATH` |",
        f"| **Windows (Portable ZIP)** | `IdleCrews-v{ver}-windows-portable.zip` | Extract ZIP first (`Extract All...`), then run `IdleCrews.exe` |",
        "| **macOS (Native 0-TCC Overlay)** | `brew install gadzillachannel/tap/idlecrews && idlecrews` | Native Swift floating overlay + Menu Bar with **zero macOS privacy prompts** |",
        f"| **Linux / Source ZIP (Python 3.9+)** | `IdleCrews-v{ver}-source.zip` | Extract ZIP and run `./Start_Linux.sh`, `Start_Mac.command`, or `Start_Overlay.bat` |",
        "",
        "> **Windows SmartScreen Note:** Community open-source builds are currently unsigned. If Windows shows *\"Windows protected your PC\"* on first launch, click **More info → Run anyway**. You can verify every download against `SHA256SUMS.txt` attached below.",
        "",
        f"## What's Changed in v{ver}",
        "",
    ]

    section = extract_changelog_section(changelog_text, ver)
    if section:
        lines.append(section)
    else:
        lines.append(
            f"See the full release history in [CHANGELOG.md]({changelog_url}) and the auto-generated changelog link below."
        )

    return "\n".join(lines).rstrip() + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build GitHub Release Notes from CHANGELOG.md")
    parser.add_argument("--version", required=True, help="Release version (e.g. 1.1.0 or v1.1.0)")
    parser.add_argument("--changelog", default=str(ROOT / "CHANGELOG.md"), help="Path to CHANGELOG.md")
    parser.add_argument("--repo", default="gadzillachannel/IdleCrews", help="GitHub owner/repo slug")
    parser.add_argument("--out", default="", help="Output markdown path (prints to stdout if omitted)")
    args = parser.parse_args(argv)

    cl_path = Path(args.changelog)
    cl_text = cl_path.read_text(encoding="utf-8-sig") if cl_path.is_file() else ""
    rendered = build_release_notes(args.version, cl_text, repo=args.repo)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(rendered.replace("\r\n", "\n").encode("utf-8"))
        print(f"[OK] Generated release notes for v{normalize_version(args.version)}: {out_path} ({len(rendered)} chars)")
    else:
        sys.stdout.buffer.write(rendered.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
