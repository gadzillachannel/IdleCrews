# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the zero-backend interactive GitHub Pages Web Demo into dist/web_demo/.

Copies the exact live UI assets from `ui/` (zero engine duplication!) and injects
`demo_static_shim.js` ONLY into the generated static index.html so visitors from
YouTube/TikTok/Reels can play with IdleCrews in 2 seconds before downloading.

Usage:
    python scripts/build_web_demo.py [--out dist/web_demo] [--verify]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "ui"

STAGE_FILES = [
    "primitives.js",
    "world_scenery.js",
    "holo_fx.js",
    "crew_poses.js",
    "crew_renderer.js",
    "labels_ui.js",
]


def build_web_demo(out_dir: Path) -> None:
    resolved_out = out_dir.resolve()
    resolved_root = ROOT.resolve()
    if resolved_out == resolved_root or resolved_out in resolved_root.parents:
        raise ValueError(f"Refusing to overwrite dangerous output directory: {resolved_out}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "stage").mkdir(parents=True, exist_ok=True)

    for name in ("i18n.js", "engine3d.js", "demo_static_shim.js"):
        src = UI_DIR / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing UI file: {src}")
        shutil.copy2(src, out_dir / name)

    for name in STAGE_FILES:
        src = UI_DIR / "stage" / name
        if not src.is_file():
            raise FileNotFoundError(f"Missing stage file: {src}")
        shutil.copy2(src, out_dir / "stage" / name)

    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    # Convert root-relative /stage/... & /i18n.js & /engine3d.js paths to relative paths
    # so GitHub Pages subpath hosting (https://<user>.github.io/IdleCrews/) loads 100% cleanly!
    html = (
        html.replace('src="/i18n.js"', 'src="./i18n.js"')
        .replace('src="/engine3d.js"', 'src="./engine3d.js"')
        .replace('src="/stage/', 'src="./stage/')
    )

    shim_tag = (
        '  <script>window.__IDLECREWS_STATIC_DEMO__ = true;</script>\n'
        '  <script src="./demo_static_shim.js"></script>\n'
        '  <script src="./i18n.js"></script>'
    )
    marker = '  <script src="./i18n.js"></script>'
    if marker not in html:
        raise RuntimeError("Could not locate i18n.js script tag in ui/index.html")
    html = html.replace(marker, shim_tag, 1)

    # Add GitHub Pages favicon & social preview meta tags cleanly inside <head>
    meta_tags = (
        '  <link rel="icon" href="./favicon.ico" />\n'
        '  <meta name="description" content="IdleCrews — Interactive 3D mini-crew companion for AI coding sessions & local GPU workflows (0 AI tokens, free & open-source)." />\n'
        '  <meta property="og:title" content="IdleCrews — Live Interactive 3D Web Demo" />\n'
        '  <meta property="og:description" content="Try IdleCrews live in your browser (0 AI tokens). Free open-source companion for Antigravity, Claude Code, Grok Build (Cursor), Codex, ComfyUI, LM Studio &amp; Ollama." />\n'
        '  <meta property="og:image" content="https://gadzillachannel.github.io/IdleCrews/preview.png" />\n'
        '  <meta name="twitter:card" content="summary_large_image" />\n'
        '  <title>'
    )
    html = html.replace("  <title>", meta_tags, 1)

    (out_dir / "index.html").write_text(html, encoding="utf-8")
    ico_src = ROOT / "packaging" / "IdleCrews.ico"
    if ico_src.is_file():
        shutil.copy2(ico_src, out_dir / "favicon.ico")
    hero_src = ROOT / "docs" / "assets" / "hero_demo_dark.png"
    if hero_src.is_file():
        shutil.copy2(hero_src, out_dir / "preview.png")
    # Disable Jekyll processing on GitHub Pages so files serve verbatim
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")


def verify_web_demo(out_dir: Path) -> None:
    idx = out_dir / "index.html"
    if not idx.is_file():
        raise RuntimeError(f"Missing generated index.html in {out_dir}")
    txt = idx.read_text(encoding="utf-8")
    if 'src="/' in txt:
        raise RuntimeError("Found root-relative script src=\"/...\" in static web demo (breaks GitHub Pages subpath!)")
    if "__IDLECREWS_STATIC_DEMO__" not in txt or "demo_static_shim.js" not in txt:
        raise RuntimeError("Static demo shim not injected into index.html")
    if 'property="og:image"' not in txt:
        raise RuntimeError("Missing og:image meta tag in generated static web demo index.html")
    for rel in ["i18n.js", "engine3d.js", "demo_static_shim.js", ".nojekyll", "favicon.ico", "preview.png"] + [
        f"stage/{f}" for f in STAGE_FILES
    ]:
        if not (out_dir / rel).is_file():
            raise RuntimeError(f"Missing expected web demo asset: {rel}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build zero-backend IdleCrews Live Web Demo for GitHub Pages")
    parser.add_argument("--out", default=str(ROOT / "dist" / "web_demo"), help="Output directory")
    parser.add_argument("--verify", action="store_true", help="Verify generated static bundle")
    args = parser.parse_args()

    out_dir = Path(args.out)
    build_web_demo(out_dir)
    verify_web_demo(out_dir)
    file_count = sum(1 for p in out_dir.rglob("*") if p.is_file())
    total_kb = sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file()) / 1024.0
    print(f"[OK] Built zero-backend Live Web Demo: {out_dir} ({file_count} files, {total_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
