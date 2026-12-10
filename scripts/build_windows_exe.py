# SPDX-License-Identifier: GPL-3.0-or-later
"""Build standalone Windows IdleCrews.exe (--onedir portable ZIP + optional Inno Setup installer).

Guarantees:
- Generates a crisp multi-resolution Windows .ico if missing.
- Packages zero-Python standalone bundle (`dist/IdleCrews/IdleCrews.exe`) with UPX disabled.
- Verifies ZERO developer bloat (no torch/numpy/cv2/matplotlib/pytest) and ZERO private config leaks.
- Emits `dist/IdleCrews-v<ver>-windows-portable.zip`, optional `dist/IdleCrews-v<ver>-windows-setup.exe`,
  and `dist/SHA256SUMS.txt`.

Usage:
    python scripts/build_windows_exe.py [--skip-installer] [--regen-icon]
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
DIST = ROOT / "dist"
BUILD = ROOT / "build"

FORBIDDEN_BLOAT = (
    "torch",
    "numpy",
    "cv2",
    "matplotlib",
    "pandas",
    "scipy",
    "ultralytics",
    "pytest",
    "playwright",
    "selenium",
    "tkinter",
)


def _read_version() -> str:
    init_py = (ROOT / "src" / "idlecrews" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', init_py)
    return m.group(1) if m else "1.0.0"


def generate_app_icon(out_ico: Path) -> None:
    """Render a crisp 256x256 IdleCrews badge icon with Pillow and export multi-size .ico."""
    from PIL import Image, ImageDraw

    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Outer dark space rounded disc + cyan rim
    d.ellipse((18, 18, size - 18, size - 18), fill=(11, 18, 34, 255), outline=(56, 189, 248, 255), width=20)
    # Inner glowing floor ring
    d.ellipse((78, 326, size - 78, 434), fill=(16, 36, 62, 235), outline=(34, 211, 238, 230), width=10)
    # Cute mini-crew body (rounded cyan-blue tunic)
    d.rounded_rectangle((176, 252, 336, 376), radius=54, fill=(59, 130, 246, 255), outline=(147, 197, 253, 255), width=8)
    # Cute little arms
    d.rounded_rectangle((132, 266, 186, 338), radius=24, fill=(96, 165, 250, 255))
    d.rounded_rectangle((326, 266, 380, 338), radius=24, fill=(96, 165, 250, 255))
    # Cute astronaut helmet head
    d.ellipse((142, 92, 370, 294), fill=(241, 245, 249, 255), outline=(56, 189, 248, 255), width=10)
    # Dark glossy visor
    d.rounded_rectangle((176, 148, 336, 244), radius=42, fill=(15, 23, 42, 255), outline=(56, 189, 248, 220), width=6)
    # Glowing happy cyan eyes
    d.ellipse((208, 178, 240, 214), fill=(56, 189, 248, 255))
    d.ellipse((272, 178, 304, 214), fill=(56, 189, 248, 255))
    # Eye specular highlights
    d.ellipse((216, 184, 226, 194), fill=(255, 255, 255, 255))
    d.ellipse((280, 184, 290, 194), fill=(255, 255, 255, 255))
    # Cute antenna + glowing bulb
    d.line((256, 94, 256, 56), fill=(148, 163, 184, 255), width=12)
    d.ellipse((236, 34, 276, 74), fill=(34, 211, 238, 255), outline=(224, 242, 254, 255), width=6)

    out_ico.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        out_ico,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)],
    )
    print(f"[OK] Generated Windows icon: {out_ico}")


def verify_bundle(bundle_dir: Path) -> None:
    exe = bundle_dir / "IdleCrews.exe"
    if not exe.is_file():
        raise RuntimeError(f"Expected built executable missing: {exe}")

    total_bytes = 0
    bloat_hits: list[str] = []
    leak_hits: list[str] = []
    for p in bundle_dir.rglob("*"):
        if not p.is_file():
            continue
        total_bytes += p.stat().st_size
        rel = p.relative_to(bundle_dir).as_posix()
        rel_low = rel.lower()
        parts_low = {part.lower() for part in p.relative_to(bundle_dir).parts}
        for bad in FORBIDDEN_BLOAT:
            if bad in parts_low or f"{bad}." in p.name.lower():
                bloat_hits.append(rel)
                break
        if parts_low & {"config", "logs", ".overlay_profile", "edge_profile"}:
            leak_hits.append(rel)

    size_mb = total_bytes / (1024 * 1024)
    if bloat_hits:
        raise RuntimeError(f"Bloat detected in Windows bundle ({len(bloat_hits)} files): {bloat_hits[:10]}")
    if leak_hits:
        raise RuntimeError(f"Private config/log leak detected in Windows bundle: {leak_hits[:10]}")
    if size_mb > 120.0:
        raise RuntimeError(f"Bundle unexpectedly large ({size_mb:.1f} MB > 120 MB limit)")
    print(f"[OK] Verified standalone bundle: {bundle_dir} ({size_mb:.1f} MB uncompressed, 0 bloat, 0 leaks)")


def _verify_version_info_synced(version: str) -> None:
    """Fail fast if packaging/version_info.txt is out of sync with src/idlecrews/__init__.py."""
    vi_path = PACKAGING / "version_info.txt"
    if not vi_path.is_file():
        return
    txt = vi_path.read_text(encoding="utf-8")
    base_ver = version.split("-", 1)[0]
    parts = [int(p) for p in base_ver.split(".") if p.isdigit()]
    while len(parts) < 4:
        parts.append(0)
    want_tuple = f"({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})"
    want_fv = f"{parts[0]}.{parts[1]}.{parts[2]}.{parts[3]}"
    if (
        f"filevers={want_tuple}" not in txt
        or f"prodvers={want_tuple}" not in txt
        or f"StringStruct('FileVersion', '{want_fv}')" not in txt
        or f"StringStruct('ProductVersion', '{version}')" not in txt
    ):
        raise RuntimeError(
            f"packaging/version_info.txt is out of sync with __version__='{version}' "
            f"(expected filevers/prodvers={want_tuple}, FileVersion='{want_fv}', ProductVersion='{version}')"
        )


def write_portable_zip(bundle_dir: Path, out_zip: Path) -> None:
    preview_bat = (
        "@echo off\r\n"
        "pushd \"%~dp0\"\r\n"
        "if not exist \"%~dp0IdleCrews.exe\" (\r\n"
        "  echo [IdleCrews] Please EXTRACT the ZIP folder first before launching!\r\n"
        "  pause\r\n"
        "  popd\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "start \"\" \"%~dp0IdleCrews.exe\" --preview --mode demo\r\n"
        "popd\r\n"
    ).encode("ascii")

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(bundle_dir.rglob("*")):
            if not p.is_file():
                continue
            arc = f"IdleCrews/{p.relative_to(bundle_dir).as_posix()}"
            zf.write(p, arc)
        zf.writestr("IdleCrews/Start_Browser_Demo.bat", preview_bat)
        for top_name in ("Uninstall_Cleanup.bat", "README.md", "README.th.md", "SECURITY.md", "LICENSE"):
            src_top = ROOT / top_name
            if src_top.is_file():
                zf.write(src_top, f"IdleCrews/{top_name}")

    size_mb = out_zip.stat().st_size / (1024 * 1024)
    print(f"[OK] Built portable Windows ZIP: {out_zip} ({size_mb:.1f} MB)")


def find_iscc() -> Path | None:
    hit = shutil.which("iscc") or shutil.which("ISCC")
    if hit:
        return Path(hit)
    for cand in (
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ):
        if cand.is_file():
            return cand
    return None


def write_sha256sums(dist_dir: Path, version: str = "") -> Path:
    lines: list[str] = []
    prefix = f"IdleCrews-v{version}-" if version else ""
    for p in sorted(dist_dir.iterdir()):
        if not p.is_file() or p.name == "SHA256SUMS.txt":
            continue
        if p.suffix.lower() not in (".zip", ".exe"):
            continue
        if prefix and not p.name.startswith(prefix):
            continue
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {p.name}")
    out = dist_dir / "SHA256SUMS.txt"
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print(f"[OK] Wrote checksums: {out} ({len(lines)} artifact(s))")
    return out


def _ensure_isolated_build_python() -> Path:
    """Create/reuse a clean minimal venv under build/.pkg_venv with only requirements.txt + PyInstaller >=6.11."""
    venv_dir = BUILD / ".pkg_venv"
    py_exe = venv_dir / "Scripts" / "python.exe"
    if not py_exe.is_file():
        print(f"[SETUP] Creating clean isolated build venv: {venv_dir}")
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
    # Verify required packages + modern PyInstaller (>=6.11, setuptools 82+ compatible)
    chk = subprocess.run(
        [str(py_exe), "-c", "import PyInstaller, pystray, PIL, win32gui, psutil; print(PyInstaller.__version__)"],
        capture_output=True,
        text=True,
    )
    if chk.returncode != 0:
        print("[SETUP] Installing clean minimal build dependencies (requirements.txt + pyinstaller>=6.11.1)...")
        subprocess.run(
            [str(py_exe), "-m", "pip", "install", "--quiet", "--upgrade", "pip"],
            check=True,
        )
        subprocess.run(
            [str(py_exe), "-m", "pip", "install", "--quiet", "-r", str(ROOT / "requirements.txt"), "pyinstaller>=6.11.1,<7"],
            check=True,
        )
    return py_exe


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone Windows IdleCrews.exe & portable ZIP")
    parser.add_argument("--skip-installer", action="store_true", help="Skip Inno Setup compilation even if ISCC exists")
    parser.add_argument("--require-installer", action="store_true", help="Fail if Inno Setup (ISCC.exe) is missing or installer fails")
    parser.add_argument("--regen-icon", action="store_true", help="Force regenerate packaging/IdleCrews.ico")
    parser.add_argument(
        "--isolated",
        action="store_true",
        help="Build inside a clean minimal build/.pkg_venv (prevents dev-machine bloat & pkg_resources issues)",
    )
    args = parser.parse_args()

    if sys.platform != "win32":
        print("build_windows_exe.py must run on Windows.", file=sys.stderr)
        return 1

    version = _read_version()
    _verify_version_info_synced(version)
    build_py = _ensure_isolated_build_python() if args.isolated else Path(sys.executable)

    ico = PACKAGING / "IdleCrews.ico"
    if args.regen_icon or not ico.is_file():
        if args.isolated and build_py != Path(sys.executable):
            # Run icon generator inside the isolated venv where Pillow is guaranteed installed!
            subprocess.run(
                [
                    str(build_py),
                    "-c",
                    f"import importlib.util; from pathlib import Path; "
                    f"s=importlib.util.spec_from_file_location('_b', {str(Path(__file__).resolve())!r}); "
                    f"m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.generate_app_icon(Path({str(ico)!r}))",
                ],
                check=True,
            )
        else:
            generate_app_icon(ico)

    cmd = [
        str(build_py),
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD / "pyinstaller"),
        str(PACKAGING / "IdleCrews.spec"),
    ]
    print("[RUN]", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    bundle_dir = DIST / "IdleCrews"
    verify_bundle(bundle_dir)

    portable_zip = DIST / f"IdleCrews-v{version}-windows-portable.zip"
    write_portable_zip(bundle_dir, portable_zip)

    if not args.skip_installer:
        iscc = find_iscc()
        if iscc:
            iss_cmd = [str(iscc), f"/DAppVersion={version}", str(PACKAGING / "IdleCrews.iss")]
            print("[RUN]", " ".join(iss_cmd))
            r2 = subprocess.run(iss_cmd, cwd=str(ROOT))
            if r2.returncode != 0:
                return r2.returncode
            setup_exe = DIST / f"IdleCrews-v{version}-windows-setup.exe"
            if setup_exe.is_file():
                print(f"[OK] Built Windows installer: {setup_exe} ({setup_exe.stat().st_size / (1024 * 1024):.1f} MB)")
            elif args.require_installer:
                print(f"[FAIL] Expected Windows installer missing after ISCC: {setup_exe}", file=sys.stderr)
                return 1
        elif args.require_installer:
            print("[FAIL] --require-installer specified but Inno Setup (ISCC.exe) was not found!", file=sys.stderr)
            return 1
        else:
            print("[INFO] Inno Setup (ISCC.exe) not installed locally; installer builds automatically in GitHub Actions release.yml.")

    write_sha256sums(DIST, version=version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
