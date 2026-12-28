"""Unit tests for v1.1.0 public launch-readiness hardening (zero new product features)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idlecrews import __main__ as cli_main
from idlecrews import sync_titles
from idlecrews.engine import WorldEngine

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HomebrewHookPathNormalizationTests(unittest.TestCase):
    def _make_fake_homebrew_tree(self, tmp: Path) -> dict[str, Path]:
        cellar_ic = tmp / "Cellar" / "idlecrews" / "1.1.0" / "libexec"
        opt_ic = tmp / "opt" / "idlecrews" / "libexec"
        cellar_py = (
            tmp
            / "Cellar"
            / "python@3.12"
            / "3.12.9"
            / "Frameworks"
            / "Python.framework"
            / "Versions"
            / "3.12"
            / "Resources"
            / "Python.app"
            / "Contents"
            / "MacOS"
        )
        opt_py_bin = tmp / "opt" / "python@3.12" / "bin"
        for rel in ("examples", "src/idlecrews"):
            (cellar_ic / rel).mkdir(parents=True, exist_ok=True)
            (opt_ic / rel).mkdir(parents=True, exist_ok=True)
        cellar_py.mkdir(parents=True, exist_ok=True)
        opt_py_bin.mkdir(parents=True, exist_ok=True)

        fake_py_bytes = b"#!/bin/sh\n" + (b"#" * 2048) + b"\n"
        cellar_py_exe = cellar_py / "Python"
        cellar_py_exe.write_bytes(fake_py_bytes)
        opt_py_exe = opt_py_bin / "python3.12"
        opt_py_exe.write_bytes(fake_py_bytes)

        files = {}
        for key, rel in (
            ("cursor", "examples/cursor_hook.py"),
            ("claude", "examples/claude_code_hook.py"),
            ("sync", "src/idlecrews/sync_titles.py"),
        ):
            c_f = cellar_ic / rel
            o_f = opt_ic / rel
            c_f.write_text("# stub\n", encoding="utf-8")
            o_f.write_text("# stub\n", encoding="utf-8")
            files[f"{key}_cellar"] = c_f
            files[f"{key}_opt"] = o_f
        files["opt_libexec"] = opt_ic
        files["cellar_py"] = cellar_py_exe
        files["opt_py"] = opt_py_exe
        return files

    def test_cursor_and_claude_hooks_normalize_cellar_to_opt(self) -> None:
        cursor_mod = _load_module("_test_cursor_hb", ROOT / "examples" / "cursor_hook.py")
        claude_mod = _load_module("_test_claude_hb", ROOT / "examples" / "claude_code_hook.py")

        with tempfile.TemporaryDirectory(prefix="ic_hb_norm_") as td:
            tree = self._make_fake_homebrew_tree(Path(td))
            env_clean = {"IDLECREWS_HOMEBREW_OPT": "", "IDLECREWS_PYTHON_BIN": ""}

            # 1. Cellar -> opt normalization even WITHOUT env vars
            with mock.patch.dict(os.environ, env_clean, clear=False), \
                 mock.patch.object(cursor_mod.sys, "platform", "darwin"), \
                 mock.patch.object(claude_mod.sys, "platform", "darwin"):
                c_cmd = cursor_mod._build_failopen_command(
                    tree["cursor_cellar"], "beforeSubmitPrompt", str(tree["cellar_py"])
                )
                self.assertNotIn("/Cellar/", c_cmd)
                self.assertIn("/opt/idlecrews/libexec/examples/cursor_hook.py", c_cmd)
                self.assertIn("/opt/python@3.12/bin/python3.12", c_cmd)

                cl_cmd = claude_mod._build_failopen_command(
                    tree["claude_cellar"], str(tree["cellar_py"])
                )
                self.assertNotIn("/Cellar/", cl_cmd)
                self.assertIn("/opt/idlecrews/libexec/examples/claude_code_hook.py", cl_cmd)
                self.assertIn("/opt/python@3.12/bin/python3.12", cl_cmd)

                # 2. Non-Homebrew path passes through untouched
                plain_script = Path(td) / "regular_repo" / "examples" / "cursor_hook.py"
                plain_script.parent.mkdir(parents=True, exist_ok=True)
                plain_script.write_text("# plain\n", encoding="utf-8")
                plain_py = Path(td) / "usr_bin" / "python3"
                plain_py.parent.mkdir(parents=True, exist_ok=True)
                plain_py.write_bytes(b"#" * 2048)
                plain_cmd = cursor_mod._build_failopen_command(plain_script, "stop", str(plain_py))
                self.assertIn("regular_repo", plain_cmd)
                self.assertNotIn("/opt/idlecrews/", plain_cmd)

    def test_sync_titles_set_antigravity_hook_normalizes_cellar_to_opt(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_hb_sync_") as td:
            tmp = Path(td)
            tree = self._make_fake_homebrew_tree(tmp)
            hooks_file = tmp / "hooks.json"

            with mock.patch.dict(
                os.environ,
                {
                    "IDLECREWS_HOMEBREW_OPT": str(tree["opt_libexec"]),
                    "IDLECREWS_PYTHON_BIN": str(tree["opt_py"]),
                },
                clear=False,
            ), mock.patch.object(sync_titles.sys, "platform", "darwin"), mock.patch.object(
                sync_titles, "_SCRIPT_PATH", str(tree["sync_cellar"])
            ):
                ok = sync_titles.set_antigravity_hook(True, hooks_path=str(hooks_file))
                self.assertTrue(ok)
                data = json.loads(hooks_file.read_text(encoding="utf-8"))
                entry = data["idlecrews-title-sync"]
                for ev in ("SessionStart", "PreInvocation", "Stop"):
                    cmd = entry[ev][0]["command"]
                    cmd_norm = cmd.replace("\\", "/")
                    self.assertNotIn("/Cellar/", cmd_norm)
                    self.assertIn("/opt/idlecrews/libexec/src/idlecrews/sync_titles.py", cmd_norm)
                    self.assertIn("/opt/python@3.12/bin/python3.12", cmd_norm)


class ReleaseNotesBuilderTests(unittest.TestCase):
    def test_extracts_exact_version_and_handles_missing_fallback(self) -> None:
        mod = _load_module("_test_relnotes", ROOT / "scripts" / "build_release_notes.py")
        cl_text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

        notes = mod.build_release_notes("v1.1.0", cl_text, repo="gadzillachannel/IdleCrews")
        self.assertIn("## Quick Download", notes)
        self.assertIn("IdleCrews-v1.1.0-windows-setup.exe", notes)
        self.assertIn("IdleCrews-v1.1.0-windows-portable.zip", notes)
        self.assertIn("IdleCrews-v1.1.0-source.zip", notes)
        self.assertIn("brew install gadzillachannel/tap/idlecrews && idlecrews", notes)
        self.assertIn("More info → Run anyway", notes)
        self.assertIn("SHA256SUMS.txt", notes)
        self.assertIn("## What's Changed in v1.1.0", notes)
        self.assertIn("Zero-TCC Native macOS Floating Overlay", notes)
        # Must NOT bleed previous release section into v1.1.0!
        self.assertNotIn("## [1.0.2]", notes)
        self.assertNotIn("Rejected `send_message` Rollback", notes)

        # Also verify current v1.1.1 section extracts cleanly with zero v1.1.0 bleed
        notes_111 = mod.build_release_notes("v1.1.1", cl_text, repo="gadzillachannel/IdleCrews")
        self.assertIn("IdleCrews-v1.1.1-windows-setup.exe", notes_111)
        self.assertIn("## What's Changed in v1.1.1", notes_111)
        self.assertIn("Windows Auto-Launch `hooks.json` Reconciliation", notes_111)
        self.assertNotIn("## [1.1.0]", notes_111)
        self.assertNotIn("Zero-TCC Native macOS Floating Overlay & Homebrew Formula", notes_111)

        # Missing version gracefully falls back without crashing
        fb = mod.build_release_notes("9.9.9-rc1", cl_text, repo="gadzillachannel/IdleCrews")
        self.assertIn("IdleCrews-v9.9.9-rc1-windows-setup.exe", fb)
        self.assertIn("CHANGELOG.md", fb)

        # Real CLI run under cp1252 writes UTF-8 LF cleanly
        with tempfile.TemporaryDirectory(prefix="ic_rn_") as td:
            out_md = Path(td) / "release_notes.md"
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "cp1252"
            r = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build_release_notes.py"), "--version", "1.1.0", "--out", str(out_md)],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            raw = out_md.read_bytes()
            self.assertNotIn(b"\r", raw)
            self.assertIn(b"## What's Changed in v1.1.0", raw)


class DetectedToolsAndUiConsistencyTests(unittest.TestCase):
    def test_detected_tools_reports_cli_installed_flag(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_det_") as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td, "IDLECREWS_MAC_OVERLAY_BIN": "/opt/homebrew/opt/idlecrews/libexec/idlecrews-mac-overlay"}, clear=False):
                eng = WorldEngine(initial_mode="demo")
                det = eng.get_detected_tools()
                self.assertTrue(det.get("cli_installed"))
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td, "IDLECREWS_MAC_OVERLAY_BIN": "", "IDLECREWS_HOMEBREW_OPT": ""}, clear=False):
                eng2 = WorldEngine(initial_mode="demo")
                det2 = eng2.get_detected_tools()
                self.assertFalse(det2.get("cli_installed"))

    def test_ui_and_static_demo_copy_invariants(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("isMacOverlay || res.cli_installed", html)
        self.assertIn("idlecrews --install-cursor-hook", html)
        self.assertNotIn("Auto-Jump to Blank Space", html)
        self.assertIn("Auto-Park in Blank Space", html)

        shim = (ROOT / "ui" / "demo_static_shim.js").read_text(encoding="utf-8")
        self.assertIn("Crew #${slotNum}", shim)
        self.assertIn("Project ${String.fromCharCode(65 + idx)}", shim)
        self.assertNotIn("Agent ${String.fromCharCode", shim)
        self.assertNotIn("Project #${slotMap.size + 1}", shim)


class MacOverlayPidLifecycleTests(unittest.TestCase):
    def test_run_mac_overlay_writes_and_cleans_overlay_pid(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_mac_pid_") as td:
            tmp = Path(td)
            data_dir = tmp / "appdata"
            observed_pid = tmp / "observed_pid.json"
            py_helper = tmp / "fake_mac_helper.py"
            py_helper.write_text(
                f"import json, pathlib, sys\n"
                f"pf = pathlib.Path({str(data_dir / 'logs' / 'overlay.pid')!r})\n"
                f"data = json.loads(pf.read_text(encoding='utf-8')) if pf.is_file() else {{}}\n"
                f"pathlib.Path({str(observed_pid)!r}).write_text(json.dumps(data), encoding='utf-8')\n",
                encoding="utf-8",
            )
            real_popen = subprocess.Popen

            def _popen_py(cmd, *a, **kw):
                if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith(".py"):
                    cmd = [sys.executable, *cmd]
                return real_popen(cmd, *a, **kw)

            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": str(data_dir)}, clear=False), \
                 mock.patch.object(cli_main.subprocess, "Popen", side_effect=_popen_py):
                rc = cli_main._run_mac_overlay(
                    helper_bin=py_helper,
                    ui_dir=ROOT / "ui",
                    repo_root=ROOT,
                    bind_host="127.0.0.1",
                    port=0,
                    initial_mode="demo",
                    respect_saved=False,
                )
            self.assertEqual(rc, 0)
            obs = json.loads(observed_pid.read_text(encoding="utf-8"))
            self.assertEqual(obs.get("pid"), os.getpid())
            self.assertEqual(obs.get("mode"), "mac_overlay")
            self.assertGreater(int(obs.get("port") or 0), 0)
            # Cleaned up on exit
            self.assertFalse((data_dir / "logs" / "overlay.pid").exists())


class PackagingAndHygieneInvariantsTests(unittest.TestCase):
    def test_spec_formula_leak_regex_and_lf_hygiene(self) -> None:
        spec_txt = (ROOT / "packaging" / "IdleCrews.spec").read_text(encoding="utf-8")
        self.assertIn('"pystray._util.win32"', spec_txt)
        self.assertIn('"PIL.ImageGrab"', spec_txt)

        rb_bytes = (ROOT / "packaging" / "homebrew" / "idlecrews.rb.tmpl").read_bytes()
        self.assertNotIn(b"\r", rb_bytes)
        rb_txt = rb_bytes.decode("utf-8")
        self.assertIn("IDLECREWS_HOMEBREW_OPT", rb_txt)
        self.assertIn("IDLECREWS_PYTHON_BIN", rb_txt)
        self.assertIn('assert_predicate libexec/"idlecrews-mac-overlay", :executable?', rb_txt)
        self.assertIn("--uninstall-cleanup", rb_txt)

        for rel in ("Start_Mac.command", "Start_Linux.sh", "examples/webhook_examples.sh"):
            self.assertNotIn(b"\r", (ROOT / rel).read_bytes(), msg=f"CR byte found in {rel}")

        zip_mod = _load_module("_test_zip_leak", ROOT / "scripts" / "build_release_zip.py")
        self.assertIsNotNone(zip_mod.GENERIC_LEAK_RE.search(r"D:\Projects\SecretRepo\file.py"))
        self.assertIsNotNone(zip_mod.GENERIC_LEAK_RE.search(r"E:\Users\realperson\docs"))
        self.assertIsNotNone(zip_mod.GENERIC_LEAK_RE.search("/home/realdev/secret"))
        self.assertIsNone(zip_mod.GENERIC_LEAK_RE.search(r"C:\Users\Alice\IdleCrews"))
        self.assertIsNone(zip_mod.GENERIC_LEAK_RE.search("/Users/alice/IdleCrews"))
        self.assertIsNone(zip_mod.GENERIC_LEAK_RE.search("/home/linuxbrew/.linuxbrew/opt/idlecrews"))

        # Guard Python 3.9 compatibility in build_release_notes.py (Path.write_text newline= is 3.10+ only)
        rn_src = (ROOT / "scripts" / "build_release_notes.py").read_text(encoding="utf-8")
        self.assertNotIn("write_text(", rn_src)

        # Verify all 3 .bat launchers use working findstr /i /l /c:"\Microsoft\WindowsApps" (no trailing \" escape bug!)
        expected_filter = r'findstr /i /l /c:"\Microsoft\WindowsApps"'
        for bat_name in ("Start_Overlay.bat", "Start_Preview.bat", "Uninstall_Cleanup.bat"):
            bat_txt = (ROOT / bat_name).read_text(encoding="utf-8")
            self.assertIn(expected_filter, bat_txt, msg=f"{bat_name} missing working WindowsApps filter")
            self.assertNotIn(r'\Microsoft\WindowsApps\"', bat_txt, msg=f"{bat_name} has broken escaped-quote findstr")

        if sys.platform == "win32":
            with tempfile.TemporaryDirectory(prefix="ic_bat_chk_") as td:
                for path_str, exp_rc, desc in (
                    (r"C:\Users\Alice\AppData\Local\Microsoft\WindowsApps\python.exe", 0, "WindowsApps stub"),
                    (r"C:\Users\Alice\AppData\Local\Programs\Python\Python311\python.exe", 1, "real Python"),
                ):
                    bat_f = Path(td) / "probe.bat"
                    bat_f.write_bytes(
                        f'@echo off\r\necho "{path_str}" | {expected_filter} >nul 2>&1\r\nexit /b %ERRORLEVEL%\r\n'.encode("ascii")
                    )
                    r = subprocess.run(["cmd", "/d", "/c", str(bat_f)], capture_output=True, timeout=10)
                    self.assertEqual(r.returncode, exp_rc, msg=f"findstr filter mismatch on {desc}")


if __name__ == "__main__":
    unittest.main()
