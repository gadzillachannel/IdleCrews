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
    """Run .py fake helpers via sys.executable directly (avoids Windows cmd.exe & POSIX shebang path limits)."""
    if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith(".py"):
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

            # Direct repo_root/idlecrews-mac-overlay layout (Homebrew libexec/ when invoked via Antigravity hook!)
            hb_dir = root / "hb_libexec"
            hb_dir.mkdir()
            hb_bin = hb_dir / "idlecrews-mac-overlay"
            hb_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            if sys.platform != "win32":
                hb_bin.chmod(0o755)
            with mock.patch.dict(os.environ, {"IDLECREWS_MAC_OVERLAY_BIN": ""}, clear=False), \
                 mock.patch.object(cli_main.shutil, "which", return_value=None):
                found_hb = cli_main._find_mac_overlay_helper(hb_dir, hb_dir)
                self.assertEqual(found_hb, hb_bin)

            # Missing binary cleanly returns None (isolate host /usr/local & /opt/homebrew installs too!)
            empty_dir = root / "empty"
            empty_dir.mkdir()
            with mock.patch.dict(os.environ, {"IDLECREWS_MAC_OVERLAY_BIN": str(empty_dir / "missing")}, clear=False), \
                 mock.patch.object(cli_main.shutil, "which", return_value=None), \
                 mock.patch.object(cli_main.sys, "prefix", str(empty_dir)), \
                 mock.patch.object(cli_main.sys, "base_prefix", str(empty_dir)), \
                 mock.patch.object(cli_main, "_DARWIN_HELPER_FALLBACKS", ()):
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


    def test_antigravity_hook_api_get_post_and_windows_bridge_sync(self) -> None:
        """GET/POST /api/hooks/antigravity toggles overlay.json + hooks.json atomically and enforces token on Windows."""
        import urllib.error
        from idlecrews import sync_titles as st_mod
        from idlecrews.server import IdleCrewsServer

        with tempfile.TemporaryDirectory(prefix="ic_ag_hook_api_") as td:
            tmp = Path(td)
            data_dir = tmp / "appdata"
            fake_home = tmp / "home"
            (fake_home / ".gemini" / "antigravity" / "brain").mkdir(parents=True)
            fake_hooks = fake_home / ".gemini" / "config" / "hooks.json"

            _orig_set_hook = st_mod.set_antigravity_hook

            def _fake_set_hook(install: bool, hooks_path: str = "", python_exe: str = "") -> bool:
                return _orig_set_hook(install, hooks_path=str(fake_hooks), python_exe=sys.executable)

            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": str(data_dir)}, clear=False), \
                 mock.patch.object(Path, "home", return_value=fake_home), \
                 mock.patch.object(st_mod, "set_antigravity_hook", side_effect=_fake_set_hook):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="demo")
                srv.engine.live_adapter.brain_dirs = [fake_home / ".gemini" / "antigravity" / "brain"]
                srv.start_background()
                try:
                    assert srv._httpd is not None
                    port = int(srv._httpd.server_address[1])
                    base = f"http://127.0.0.1:{port}"
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                    # 1. GET initial state (disabled, Antigravity detected)
                    with opener.open(f"{base}/api/hooks/antigravity", timeout=3.0) as r:
                        g0 = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(g0["ok"])
                    self.assertFalse(g0["enabled"])
                    self.assertFalse(g0["installed"])
                    self.assertTrue(g0["antigravity_installed"])

                    # 2. POST invalid non-boolean -> 400
                    req_bad = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": "yes"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": base},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                        opener.open(req_bad, timeout=3.0)
                    self.assertEqual(ctx_bad.exception.code, 400)

                    # 3. POST enabled=True -> writes overlay.json + installs hooks.json
                    req_on = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": base},
                        method="POST",
                    )
                    with opener.open(req_on, timeout=3.0) as r:
                        p_on = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(p_on["ok"])
                    self.assertTrue(p_on["enabled"])
                    self.assertTrue(p_on["installed"])
                    ov_cfg = json.loads((data_dir / "config" / "overlay.json").read_text(encoding="utf-8"))
                    self.assertTrue(ov_cfg.get("auto_launch_with_antigravity"))
                    hooks_cfg = json.loads(fake_hooks.read_text(encoding="utf-8"))
                    self.assertIn("idlecrews-title-sync", hooks_cfg)

                    # 4. Windows overlay_bridge present: missing token -> 403, valid token -> syncs bridge + bumps rev + tray
                    bridge = mock.Mock()
                    bridge.auto_launch_with_antigravity = True
                    bridge._check_overlay_token.side_effect = lambda d: d.get("overlay_token") == "tok-ok"
                    srv.overlay_bridge = bridge

                    req_unauth = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": False}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": base},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_403:
                        opener.open(req_unauth, timeout=3.0)
                    self.assertEqual(ctx_403.exception.code, 403)

                    # Cross-origin CSRF & non-JSON Content-Type MUST be blocked even on loopback!
                    req_csrf = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": False, "overlay_token": "tok-ok"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_csrf:
                        opener.open(req_csrf, timeout=3.0)
                    self.assertEqual(ctx_csrf.exception.code, 403)

                    req_ctype = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": False, "overlay_token": "tok-ok"}).encode("utf-8"),
                        headers={"Content-Type": "text/plain", "Origin": base},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx_ct:
                        opener.open(req_ctype, timeout=3.0)
                    self.assertEqual(ctx_ct.exception.code, 415)

                    req_off = urllib.request.Request(
                        f"{base}/api/hooks/antigravity",
                        data=json.dumps({"enabled": False, "overlay_token": "tok-ok"}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Origin": base},
                        method="POST",
                    )
                    with opener.open(req_off, timeout=3.0) as r:
                        p_off = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(p_off["ok"])
                    self.assertFalse(p_off["enabled"])
                    self.assertFalse(p_off["installed"])
                    self.assertFalse(bridge.auto_launch_with_antigravity)
                    bridge._bump_rev.assert_called()
                    bridge.sync_tray_menu.assert_called()

                    # 5. Corrupt/empty JSON files on GET return HTTP 200 (never 500!), and enabled:false hook reads False
                    srv.overlay_bridge = None
                    (data_dir / "config" / "overlay.json").write_text("", encoding="utf-8")
                    fake_hooks.write_text("{not valid json", encoding="utf-8")
                    with opener.open(f"{base}/api/hooks/antigravity", timeout=3.0) as r:
                        g_corrupt = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(g_corrupt["ok"])
                    self.assertFalse(g_corrupt["enabled"])
                    self.assertFalse(g_corrupt["installed"])

                    fake_hooks.write_text(json.dumps({"idlecrews-title-sync": {"enabled": False}}), encoding="utf-8")
                    (data_dir / "config" / "overlay.json").write_text(
                        json.dumps({"auto_launch_with_antigravity": True, "keep_me": 42}),
                        encoding="utf-8",
                    )
                    with opener.open(f"{base}/api/hooks/antigravity", timeout=3.0) as r:
                        g_dis = json.loads(r.read().decode("utf-8"))
                    self.assertFalse(g_dis["installed"])
                    self.assertFalse(g_dis["enabled"])

                    # 6. Failed enable returns HTTP 400 and preserves existing overlay.json untouched
                    with mock.patch.object(st_mod, "set_antigravity_hook", return_value=False):
                        req_fail = urllib.request.Request(
                            f"{base}/api/hooks/antigravity",
                            data=json.dumps({"enabled": True}).encode("utf-8"),
                            headers={"Content-Type": "application/json", "Origin": base},
                            method="POST",
                        )
                        with self.assertRaises(urllib.error.HTTPError) as ctx_fail:
                            opener.open(req_fail, timeout=3.0)
                        self.assertEqual(ctx_fail.exception.code, 400)
                    preserved = json.loads((data_dir / "config" / "overlay.json").read_text(encoding="utf-8"))
                    self.assertEqual(preserved.get("keep_me"), 42)
                finally:
                    srv.stop()

    def test_darwin_autolaunch_passes_overlay_flag_and_utf8(self) -> None:
        from idlecrews import sync_titles as st_mod

        captured = {}

        def _fake_popen(cmd, **kwargs):
            captured["cmd"] = list(cmd)
            captured["env"] = dict(kwargs.get("env") or {})
            captured["start_new_session"] = kwargs.get("start_new_session")
            return mock.Mock()

        with mock.patch.object(st_mod.sys, "platform", "darwin"), \
             mock.patch("subprocess.Popen", side_effect=_fake_popen):
            ok = st_mod._spawn_idlecrews_overlay()
        self.assertTrue(ok)
        self.assertIn("--overlay", captured["cmd"])
        self.assertIn("--mode", captured["cmd"])
        self.assertEqual(captured["env"].get("PYTHONUTF8"), "1")
        self.assertTrue(captured["start_new_session"])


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
            "set_only_on_ai_apps",
            "set_dodge_cursor",
            "set_menu_open",
            "focus_app",
            "set_size_preset",
            "/api/hooks/antigravity",
            "const hasShell = isOverlay && (avail || isMacOverlay);",
        ):
            self.assertIn(token, html)
        # Only pixel-scanning Screen-Recording controls remain Windows-only!
        for win_only_id in ("qmAutoBlank", "qmSizeAuto", "btnBlankMini"):
            self.assertRegex(html, rf'qm-win-only[^>]*id="{win_only_id}"|id="{win_only_id}"[^>]*qm-win-only')
        # Zero-TCC macOS features MUST NOT carry qm-win-only!
        for mac_enabled_id in ("qmDodgeMouse", "qmOnlyAi", "qmAutoLaunch"):
            self.assertNotRegex(html, rf'class="[^"]*qm-win-only[^"]*"[^>]*id="{mac_enabled_id}"|id="{mac_enabled_id}"[^>]*class="[^"]*qm-win-only[^"]*"')
        # Regression guard: ensure macOS crew-click toasts use real i18n keys, never nonexistent keys
        self.assertNotIn('"toast.copied"', html)
        self.assertNotIn('"toast.focused"', html)
        # Bouncy-ball FX & Click-Through 3D hover cards via __idlecrewsMacSync
        self.assertIn("patch.bounce", html)
        self.assertIn("patch.pointer", html)
        self.assertIn("stage.triggerBounce", html)
        self.assertIn("stage.setExternalPointer", html)

    def test_i18n_defines_mac_click_through_strings_in_all_5_languages(self) -> None:
        js = (ROOT / "ui" / "i18n.js").read_text(encoding="utf-8")
        self.assertEqual(js.count('"qm.click_through_sub_mac"'), 5)
        self.assertEqual(js.count('"toast.click_through_mac"'), 5)

    def test_homebrew_formula_template_is_valid(self) -> None:
        import re

        tmpl = (ROOT / "packaging" / "homebrew" / "idlecrews.rb.tmpl").read_text(encoding="utf-8")
        for token in ("__VERSION__", "__SHA256__", "swiftc", "IDLECREWS_MAC_OVERLAY_BIN", "opt_libexec", "python@3.12"):
            self.assertIn(token, tmpl)
        self.assertNotIn("write_env_script", tmpl)
        self.assertNotIn("\r", tmpl)
        m_desc = re.search(r'(?m)^\s*desc\s+"([^"]+)"', tmpl)
        self.assertIsNotNone(m_desc)
        self.assertLessEqual(len(m_desc.group(1)), 80, "Homebrew brew audit --strict requires desc <= 80 chars")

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

        for required_tok in (
            "set_only_on_ai_apps",
            "set_dodge_cursor",
            "set_menu_open",
            "focus_app",
            "onlyOnAiApps",
            "dodgeCursor",
            "didActivateApplicationNotification",
            "NSEvent.mouseLocation",
            "startBounceAnimation",
            "emitBounceFX",
            "pollClickThroughPointer",
            "recentDodgeSpots",
            "clearHoverState",
        ):
            self.assertIn(required_tok, code_only, f"Missing 0-TCC macOS feature token {required_tok!r} in overlay_mac.swift")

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
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(build.returncode, 0, f"swiftc failed:\n{build.stdout}\n{build.stderr}")

            ver_run = subprocess.run([str(out_bin), "--version"], capture_output=True, text=True, encoding="utf-8", timeout=10)
            self.assertEqual(ver_run.returncode, 0)
            self.assertIn(idlecrews.__version__, ver_run.stdout)

            bad_url = subprocess.run(
                [str(out_bin), "--url", "https://example.com/", "--port", "47821"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertNotEqual(bad_url.returncode, 0, "Non-loopback --url must fail closed")


if __name__ == "__main__":
    unittest.main()
