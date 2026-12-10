# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for frozen-EXE path resolution, hook safety when frozen, and static Web Demo build."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import idlecrews.paths as paths_mod
import idlecrews.sync_titles as sync_titles_mod

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PackagingAndFrozenTests(unittest.TestCase):
    def test_frozen_paths_resolve_exe_dir_and_meipass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "IdleCrews.exe"
            fake_mei = Path(td) / "_internal"
            fake_mei.mkdir(parents=True, exist_ok=True)
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(fake_mei), create=True), \
                 mock.patch.object(sys, "executable", str(fake_exe)):
                self.assertTrue(paths_mod.is_frozen())
                self.assertEqual(paths_mod.get_repo_root(), Path(td).resolve())
                self.assertEqual(paths_mod.get_bundle_root(), fake_mei.resolve())

    def test_frozen_hook_installers_never_write_exe_path_as_python(self) -> None:
        claude_mod = _load_module("_ic_claude_frozen_test", REPO_ROOT / "examples" / "claude_code_hook.py")
        cursor_mod = _load_module("_ic_cursor_frozen_test", REPO_ROOT / "examples" / "cursor_hook.py")

        with tempfile.TemporaryDirectory() as td:
            fake_exe = str(Path(td) / "IdleCrews.exe")
            claude_cfg = Path(td) / "claude_settings.json"
            cursor_cfg = Path(td) / "cursor_hooks.json"
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "executable", fake_exe), \
                 mock.patch.dict("os.environ", {"PATH": "", "LOCALAPPDATA": td, "WINDIR": td}), \
                 mock.patch("shutil.which", return_value=None), \
                 mock.patch("glob.glob", return_value=[]):
                ok_c, msg_c = claude_mod.install_claude_hook(settings_path=claude_cfg)
                ok_u, msg_u = cursor_mod.install_cursor_hook(hooks_path=cursor_cfg)
                py_sync = sync_titles_mod._resolve_console_python()
                self.assertFalse(ok_c)
                self.assertIn("Python", msg_c)
                self.assertFalse(claude_cfg.exists())
                self.assertEqual(py_sync, "")
                if sys.platform == "win32":
                    # On Windows without system Python, Cursor hook installs zero-Python PowerShell fallback (NEVER IdleCrews.exe!)
                    self.assertTrue(ok_u, msg_u)
                    self.assertIn("zero-Python", msg_u)
                    self.assertTrue(cursor_cfg.exists())
                    raw_u = cursor_cfg.read_text(encoding="utf-8")
                    self.assertIn("cursor_hook.ps1", raw_u)
                    self.assertNotIn("IdleCrews.exe", raw_u)
                    self.assertTrue((Path(td) / "IdleCrews" / "hooks" / "cursor_hook.ps1").is_file())
                else:
                    self.assertFalse(ok_u)
                    self.assertIn("Python", msg_u)
                    self.assertFalse(cursor_cfg.exists())

    def test_resolve_hook_python_skips_windowsapps_stub_in_path(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows-specific PATH stub ordering test")
        cursor_mod = _load_module("_ic_cursor_path_test", REPO_ROOT / "examples" / "cursor_hook.py")
        with tempfile.TemporaryDirectory() as td:
            stub_dir = Path(td) / "Microsoft" / "WindowsApps"
            stub_dir.mkdir(parents=True, exist_ok=True)
            (stub_dir / "python.exe").write_bytes(b"")
            real_dir = Path(td) / "RealPython"
            real_dir.mkdir(parents=True, exist_ok=True)
            real_py = real_dir / "python.exe"
            real_py.write_bytes(b"MZ" + b"\x00" * 4096)
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.dict("os.environ", {"PATH": f"{stub_dir};{real_dir}"}):
                found = cursor_mod._resolve_hook_python()
                self.assertEqual(Path(found).resolve(), real_py.resolve())

    def test_windowsapps_zero_byte_python_stub_is_rejected(self) -> None:
        claude_mod = _load_module("_ic_claude_stub_test", REPO_ROOT / "examples" / "claude_code_hook.py")
        cursor_mod = _load_module("_ic_cursor_stub_test", REPO_ROOT / "examples" / "cursor_hook.py")
        with tempfile.TemporaryDirectory() as td:
            stub_dir = Path(td) / "Microsoft" / "WindowsApps"
            stub_dir.mkdir(parents=True, exist_ok=True)
            stub_py = stub_dir / "python.exe"
            stub_py.write_bytes(b"")
            self.assertFalse(claude_mod._is_real_python_exe(str(stub_py)))
            self.assertFalse(cursor_mod._is_real_python_exe(str(stub_py)))
            self.assertFalse(sync_titles_mod._is_real_python_exe(str(stub_py)))

    def test_gui_exe_none_stdio_never_crashes_main(self) -> None:
        import idlecrews.__main__ as main_mod

        orig_out, orig_err = sys.stdout, sys.stderr
        try:
            sys.stdout = None
            sys.stderr = None
            with self.assertRaises(SystemExit) as cm:
                main_mod.main(["--version"])
            self.assertEqual(cm.exception.code, 0)
        finally:
            if sys.stdout not in (None, orig_out):
                sys.stdout.close()
            if sys.stderr not in (None, orig_err):
                sys.stderr.close()
            sys.stdout = orig_out
            sys.stderr = orig_err

    def test_build_web_demo_produces_valid_subpath_safe_bundle(self) -> None:
        web_mod = _load_module("_ic_web_demo_test", REPO_ROOT / "scripts" / "build_web_demo.py")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "web_demo"
            web_mod.build_web_demo(out)
            web_mod.verify_web_demo(out)
            html = (out / "index.html").read_text(encoding="utf-8")
            self.assertIn("./demo_static_shim.js", html)
            self.assertIn("./stage/labels_ui.js", html)
            self.assertNotIn('src="/stage/', html)


if __name__ == "__main__":
    unittest.main()
