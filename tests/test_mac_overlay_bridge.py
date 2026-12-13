"""Unit & integration tests for the macOS Manual Overlay launcher & UI bridge."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from idlecrews import __main__ as cli_main

ROOT = Path(__file__).resolve().parents[1]
_REAL_POPEN = subprocess.Popen


def _make_fake_helper(tmp_dir: Path, script_body: str) -> Path:
    """Create a real runnable Python helper script for cross-OS subprocess lifecycle tests."""
    py_file = tmp_dir / "idlecrews-mac-overlay.py"
    py_file.write_text(f"#!{sys.executable}\n{script_body}", encoding="utf-8")
    if sys.platform != "win32":
        py_file.chmod(py_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return py_file


def _popen_py_helper(cmd, *args, **kwargs):
    """Run .py fake helpers via sys.executable directly (avoids Windows cmd.exe splitting '&' in URLs)."""
    if sys.platform == "win32" and isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith(".py"):
        cmd = [sys.executable, *cmd]
    return _REAL_POPEN(cmd, *args, **kwargs)


class MacOverlayHelperDiscoveryTests(unittest.TestCase):
    def test_find_helper_env_override_and_libexec(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_mac_find_") as td:
            root = Path(td)
            helper = _make_fake_helper(root, "import sys\nsys.exit(0)\n")
            with mock.patch.dict(os.environ, {"IDLECREWS_MAC_OVERLAY_BIN": str(helper)}, clear=False):
                found = cli_main._find_mac_overlay_helper(root, root)
                self.assertEqual(found, helper)

            libexec_dir = root / "libexec"
            libexec_dir.mkdir()
            libexec_bin = libexec_dir / "idlecrews-mac-overlay"
            libexec_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            if sys.platform != "win32":
                libexec_bin.chmod(0o755)
            with mock.patch.dict(os.environ, {"IDLECREWS_MAC_OVERLAY_BIN": ""}, clear=False), \
                 mock.patch.object(cli_main.shutil, "which", return_value=None):
                found2 = cli_main._find_mac_overlay_helper(root, root)
                self.assertEqual(found2, libexec_bin)

            # Missing binary cleanly returns None
            empty_dir = root / "empty"
            empty_dir.mkdir()
            with mock.patch.dict(os.environ, {"IDLECREWS_MAC_OVERLAY_BIN": str(empty_dir / "missing")}, clear=False), \
                 mock.patch.object(cli_main.shutil, "which", return_value=None), \
                 mock.patch.object(cli_main.sys, "prefix", str(empty_dir)), \
                 mock.patch.object(cli_main.sys, "base_prefix", str(empty_dir)):
                self.assertIsNone(cli_main._find_mac_overlay_helper(empty_dir, empty_dir))


class MacOverlayLifecycleTests(unittest.TestCase):
    def test_run_mac_overlay_passes_expected_args_and_serves_state(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_mac_life_") as td:
            tmp = Path(td)
            out_json = tmp / "helper_report.json"
            body = f"""
import json, sys, urllib.request
args = sys.argv[1:]
kv = {{}}
for i in range(0, len(args) - 1, 2):
    kv[args[i]] = args[i + 1]
url = kv.get("--url", "")
port = kv.get("--port", "")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({{}}))
with opener.open(f"http://127.0.0.1:{{port}}/api/state", timeout=3.0) as r:
    state = json.loads(r.read().decode("utf-8"))
report = {{
    "url": url,
    "port": port,
    "server_pid": kv.get("--server-pid", ""),
    "data_dir": kv.get("--data-dir", ""),
    "mode": state.get("mode"),
    "crews": len(state.get("crews", [])),
}}
with open({str(out_json)!r}, "w", encoding="utf-8") as fh:
    json.dump(report, fh)
"""
            helper = _make_fake_helper(tmp, body)
            data_dir = tmp / "appdata"
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": str(data_dir)}, clear=False), \
                 mock.patch.object(cli_main.subprocess, "Popen", side_effect=_popen_py_helper):
                rc = cli_main._run_mac_overlay(
                    helper_bin=helper,
                    ui_dir=ROOT / "ui",
                    repo_root=ROOT,
                    bind_host="127.0.0.1",
                    port=0,
                    initial_mode="demo",
                    respect_saved=False,
                )
            self.assertEqual(rc, 0)
            self.assertTrue(out_json.is_file(), "Fake helper did not write report")
            rep = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertIn("/?overlay=1&mac=1", rep["url"])
            self.assertEqual(rep["server_pid"], str(os.getpid()))
            self.assertEqual(Path(rep["data_dir"]).resolve(), data_dir.resolve())
            self.assertEqual(rep["mode"], "demo")
            self.assertGreaterEqual(rep["crews"], 3)

    def test_run_mac_overlay_shutdown_endpoint_stops_helper_and_server(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ic_mac_stop_") as td:
            tmp = Path(td)
            ready_file = tmp / "ready_port.txt"
            body = f"""
import sys, time
args = sys.argv[1:]
port = args[args.index("--port") + 1]
with open({str(ready_file)!r}, "w", encoding="utf-8") as fh:
    fh.write(port)
time.sleep(30)
"""
            helper = _make_fake_helper(tmp, body)
            data_dir = tmp / "appdata"
            result: dict[str, int] = {}

            def _runner() -> None:
                with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": str(data_dir)}, clear=False), \
                     mock.patch.object(cli_main.subprocess, "Popen", side_effect=_popen_py_helper):
                    result["rc"] = cli_main._run_mac_overlay(
                        helper_bin=helper,
                        ui_dir=ROOT / "ui",
                        repo_root=ROOT,
                        bind_host="127.0.0.1",
                        port=0,
                        initial_mode="demo",
                        respect_saved=False,
                    )

            th = threading.Thread(target=_runner, daemon=True)
            th.start()
            deadline = time.monotonic() + 8.0
            while not ready_file.is_file() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready_file.is_file(), "Helper never reached ready state")
            port = int(ready_file.read_text(encoding="utf-8").strip())

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/overlay/shutdown",
                data=b"{}",
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
                method="POST",
            )
            with opener.open(req, timeout=3.0) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(payload.get("ok"))

            th.join(timeout=6.0)
            self.assertFalse(th.is_alive(), "_run_mac_overlay did not stop after /api/overlay/shutdown")
            self.assertEqual(result.get("rc"), 0)

    def test_darwin_cli_dispatch_auto_launch_and_fallback(self) -> None:
        fake_bin = Path("/usr/local/bin/idlecrews-mac-overlay")
        with mock.patch.object(cli_main.sys, "platform", "darwin"), \
             mock.patch.object(cli_main, "_find_mac_overlay_helper", return_value=fake_bin), \
             mock.patch.object(cli_main, "_run_mac_overlay", return_value=0) as run_mac, \
             mock.patch.dict(os.environ, {"SSH_TTY": "", "SSH_CONNECTION": ""}, clear=False):
            # Default launch on macOS with helper installed -> uses native overlay
            self.assertEqual(cli_main.main(["--mode", "demo"]), 0)
            run_mac.assert_called_once()

        # --preview bypasses macOS overlay even when helper exists
        with mock.patch.object(cli_main.sys, "platform", "darwin"), \
             mock.patch.object(cli_main, "_find_mac_overlay_helper", return_value=fake_bin), \
             mock.patch.object(cli_main, "_run_mac_overlay", return_value=0) as run_mac, \
             mock.patch.object(cli_main.IdleCrewsServer, "serve_forever", return_value=None) as serve_fn:
            self.assertEqual(cli_main.main(["--mode", "demo", "--preview", "--no-browser", "--port", "0"]), 0)
            run_mac.assert_not_called()
            serve_fn.assert_called_once()

        # --overlay without helper falls back cleanly to browser preview
        with mock.patch.object(cli_main.sys, "platform", "darwin"), \
             mock.patch.object(cli_main, "_find_mac_overlay_helper", return_value=None), \
             mock.patch.object(cli_main, "_run_mac_overlay", return_value=0) as run_mac, \
             mock.patch.object(cli_main.IdleCrewsServer, "serve_forever", return_value=None) as serve_fn:
            self.assertEqual(cli_main.main(["--mode", "demo", "--overlay", "--no-browser", "--port", "0"]), 0)
            run_mac.assert_not_called()
            serve_fn.assert_called_once()


class MacOverlayStaticBridgeTests(unittest.TestCase):
    def test_index_html_mac_bridge_and_win_only_gating(self) -> None:
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        for token in (
            'qs.get("mac") === "1"',
            "idlecrewsOverlay",
            "idlecrewsDrag",
            "window.__idlecrewsMacSync",
            "body.mac-overlay .qm-win-only",
            "qm.click_through_sub_mac",
            "toast.click_through_mac",
            "set_click_through",
            "set_size_preset",
        ):
            self.assertIn(token, html)
        for win_only_id in ("qmAutoBlank", "qmDodgeMouse", "qmOnlyAi", "qmAutoLaunch", "qmSizeAuto"):
            self.assertRegex(html, rf'qm-win-only[^>]*id="{win_only_id}"|id="{win_only_id}"[^>]*qm-win-only')

    def test_i18n_defines_mac_click_through_strings_in_all_5_languages(self) -> None:
        js = (ROOT / "ui" / "i18n.js").read_text(encoding="utf-8")
        self.assertEqual(js.count('"qm.click_through_sub_mac"'), 5)
        self.assertEqual(js.count('"toast.click_through_mac"'), 5)

    def test_homebrew_formula_template_is_valid(self) -> None:
        tmpl = (ROOT / "packaging" / "homebrew" / "idlecrews.rb.tmpl").read_text(encoding="utf-8")
        for token in ("__VERSION__", "__SHA256__", "swiftc", "IDLECREWS_MAC_OVERLAY_BIN", "python@3.12"):
            self.assertIn(token, tmpl)
        self.assertNotIn("write_env_script", tmpl)
        self.assertNotIn("\r", tmpl)

    def test_swift_overlay_zero_tcc_and_info_plist_version_sync(self) -> None:
        import plistlib
        import re
        import idlecrews

        swift_path = ROOT / "packaging" / "macos" / "overlay_mac.swift"
        plist_path = ROOT / "packaging" / "macos" / "Info.plist"
        self.assertTrue(swift_path.is_file(), "packaging/macos/overlay_mac.swift missing")
        self.assertTrue(plist_path.is_file(), "packaging/macos/Info.plist missing")

        swift_src = swift_path.read_text(encoding="utf-8")
        # Strip line comments before auditing forbidden macOS TCC APIs
        code_only = "\n".join(line.split("//", 1)[0] for line in swift_src.splitlines())
        for forbidden in (
            "ScreenCaptureKit",
            "CGWindowListCreateImage",
            "CGRequestScreenCaptureAccess",
            "AXUIElement",
            "CGEventTap",
            "addGlobalMonitorForEvents",
        ):
            self.assertNotIn(forbidden, code_only, f"Zero-TCC violation: forbidden API {forbidden!r} in overlay_mac.swift")

        m_ver = re.search(r'kFallbackVersion\s*=\s*"([^"]+)"', swift_src)
        self.assertIsNotNone(m_ver, "kFallbackVersion missing from overlay_mac.swift")
        self.assertEqual(m_ver.group(1), idlecrews.__version__)

        plist_data = plistlib.loads(plist_path.read_bytes())
        self.assertTrue(plist_data.get("LSUIElement"))
        self.assertTrue((plist_data.get("NSAppTransportSecurity") or {}).get("NSAllowsLocalNetworking"))
        self.assertEqual(plist_data.get("CFBundleShortVersionString"), idlecrews.__version__)
        self.assertEqual(plist_data.get("CFBundleVersion"), idlecrews.__version__)

    def test_swift_overlay_compiles_and_validates_cli_on_macos(self) -> None:
        import shutil
        import idlecrews

        if sys.platform != "darwin" or not shutil.which("swiftc"):
            self.skipTest("macOS swiftc compile test")

        with tempfile.TemporaryDirectory(prefix="ic_swift_build_") as td:
            out_bin = Path(td) / "idlecrews-mac-overlay"
            build = subprocess.run(
                [
                    "swiftc",
                    "-O",
                    "-warnings-as-errors",
                    "-framework", "AppKit",
                    "-framework", "WebKit",
                    "-Xlinker", "-sectcreate",
                    "-Xlinker", "__TEXT",
                    "-Xlinker", "__info_plist",
                    "-Xlinker", str(ROOT / "packaging" / "macos" / "Info.plist"),
                    "-o", str(out_bin),
                    str(ROOT / "packaging" / "macos" / "overlay_mac.swift"),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(build.returncode, 0, f"swiftc failed:\n{build.stdout}\n{build.stderr}")

            ver_run = subprocess.run([str(out_bin), "--version"], capture_output=True, text=True, timeout=10)
            self.assertEqual(ver_run.returncode, 0)
            self.assertIn(idlecrews.__version__, ver_run.stdout)

            bad_url = subprocess.run(
                [str(out_bin), "--url", "https://example.com/", "--port", "47821"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad_url.returncode, 0, "Non-loopback --url must fail closed")


if __name__ == "__main__":
    unittest.main()
