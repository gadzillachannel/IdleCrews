"""Unit & integration tests for Batch 4 Hardening (P0-7, P1-D1..P1-D6, Cross-OS & Frozen EXE)."""
from __future__ import annotations

import json
import os
import sys
import sysconfig
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import idlecrews.__main__ as main_mod
import idlecrews.sync_titles as sync_titles_mod
from idlecrews.server import IdleCrewsServer

ROOT = Path(__file__).resolve().parents[1]


class Batch4PackagingHardeningTests(unittest.TestCase):
    def test_p1_d4_frozen_windows_antigravity_hook_works_without_python(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows frozen .exe hook test")
        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "Dev$1 ไทย" / "IdleCrews.exe"
            fake_exe.parent.mkdir(parents=True, exist_ok=True)
            fake_exe.write_bytes(b"MZ" + b"\x00" * 2048)
            hooks_json = Path(td) / "hooks.json"
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "executable", str(fake_exe)), \
                 mock.patch.dict(os.environ, {"PATH": "", "WINDIR": td}), \
                 mock.patch("shutil.which", return_value=None), \
                 mock.patch("glob.glob", return_value=[]):
                ok = sync_titles_mod.set_antigravity_hook(True, hooks_path=str(hooks_json))
                self.assertTrue(ok, "Frozen Windows .exe failed to install Antigravity Auto-Launch hook without Python!")
                data = json.loads(hooks_json.read_text(encoding="utf-8"))
                self.assertIn("idlecrews-title-sync", data)
                cmd = data["idlecrews-title-sync"]["SessionStart"][0]["command"]
                self.assertIn("--sync-titles-hook session_start", cmd)
                self.assertIn("[char]36", cmd)  # $ safely encoded against PowerShell expansion!
                self.assertTrue(sync_titles_mod.set_antigravity_hook(False, hooks_path=str(hooks_json)))
                data2 = json.loads(hooks_json.read_text(encoding="utf-8"))
                self.assertNotIn("idlecrews-title-sync", data2)

    def test_p1_d5_share_data_roots_includes_sysconfig_data_path(self) -> None:
        roots = main_mod._share_data_roots()
        expected = Path(sysconfig.get_path("data")) / "share" / "idlecrews"
        self.assertIn(expected, roots)

    def test_p1_d6_release_zip_excludes_egg_info(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("_ic_brz", str(ROOT / "scripts" / "build_release_zip.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        files = mod.collect_files()
        egg_hits = [p for p in files if any(part.endswith((".egg-info", ".dist-info")) for part in p.relative_to(ROOT).parts)]
        self.assertEqual(egg_hits, [], f"egg-info leaked into release ZIP file list: {egg_hits}")

    def test_p1_d3_mode_demo_switches_already_running_live_server(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.start_background()
                port = int(srv._httpd.server_address[1])
                try:
                    self.assertEqual(srv.engine.mode, "live")
                    rc = main_mod.main(["--preview", "--mode", "demo", "--no-browser", "--port", str(port)])
                    self.assertEqual(rc, 0)
                    self.assertEqual(srv.engine.mode, "demo", "--mode demo did not switch already-running live server!")
                finally:
                    srv.stop()

    def test_shell_launchers_strict_lf_hygiene_and_user_path_priority(self) -> None:
        for fname in ("Start_Mac.command", "Start_Linux.sh"):
            raw = (ROOT / fname).read_bytes()
            self.assertNotIn(b"\r", raw, f"CR found in {fname}")
        mac_txt = (ROOT / "Start_Mac.command").read_text(encoding="utf-8")
        self.assertIn('export PATH="$PATH:/opt/homebrew/bin', mac_txt)

    def test_r1_p0_4file_version_sync_and_4part_fileversion(self) -> None:
        import importlib.util
        import re
        import idlecrews

        v = idlecrews.__version__
        pj = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pj)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), v)
        parts = [int(x) for x in v.split("-", 1)[0].split(".") if x.isdigit()]
        while len(parts) < 4:
            parts.append(0)
        vt = f"({parts[0]}, {parts[1]}, {parts[2]}, {parts[3]})"
        fv = f"{parts[0]}.{parts[1]}.{parts[2]}.{parts[3]}"
        vi = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
        self.assertIn(f"filevers={vt}", vi)
        self.assertIn(f"prodvers={vt}", vi)
        self.assertIn(f"StringStruct('FileVersion', '{fv}')", vi)
        self.assertIn(f"StringStruct('ProductVersion', '{v}')", vi)
        iss = (ROOT / "packaging" / "IdleCrews.iss").read_text(encoding="utf-8")
        self.assertIn(f'#define AppVersion "{v}"', iss)

        spec = importlib.util.spec_from_file_location("_ic_bwe", str(ROOT / "scripts" / "build_windows_exe.py"))
        assert spec and spec.loader
        bwe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bwe)
        bwe._verify_version_info_synced(v)

    def test_r1_p2_check_overlay_imports_cli_flag(self) -> None:
        import importlib.util

        if sys.platform == "win32":
            if not all(importlib.util.find_spec(m) is not None for m in ("pystray", "win32gui", "PIL", "psutil")):
                self.skipTest("Optional Windows overlay deps not installed in zero-dep CI matrix")
        rc = main_mod.main(["--check-overlay-imports"])
        self.assertEqual(rc, 0)

    def test_server_stop_fences_background_title_sync_and_demo_mode_stays_lazy(self) -> None:
        """Demo mode must not eagerly spawn Antigravity title fetches, and srv.stop() must fence late disk writes."""
        import threading
        from idlecrews.adapters import antigravity as ag_mod

        # 1. Demo-mode server does NOT spawn idlecrews-titles-bg even when LS env vars are present
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(
                os.environ,
                {
                    "IDLECREWS_DATA_DIR": td,
                    "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:53001",
                    "ANTIGRAVITY_CSRF_TOKEN": "tok-demo",
                },
                clear=False,
            ), mock.patch.object(ag_mod._NO_PROXY_OPENER, "open") as m_open:
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="demo")
                srv.start_background()
                try:
                    self.assertIsNone(srv.engine.live_adapter._titles_thread)
                    m_open.assert_not_called()
                finally:
                    srv.stop()

        # 2. Live-mode server with an in-flight LS title fetch MUST NOT write cache files after srv.stop()
        entered_http = threading.Event()
        release_http = threading.Event()
        fake_body = json.dumps({
            "conversations": [
                {
                    "id": "conv-late-1",
                    "annotations": {"title": "Late Title"},
                    "metadata": {"projectId": "proj-late"},
                }
            ]
        }).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, _n: int = -1) -> bytes:
                return fake_body

        def _slow_open(_req, timeout=15.0):
            entered_http.set()
            release_http.wait(timeout=3.0)
            return _FakeResp()

        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td) / "config"
            with mock.patch.dict(
                os.environ,
                {
                    "IDLECREWS_DATA_DIR": td,
                    "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:53001",
                    "ANTIGRAVITY_CSRF_TOKEN": "tok-live",
                },
                clear=False,
            ), mock.patch.object(ag_mod._NO_PROXY_OPENER, "open", side_effect=_slow_open):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.start_background()
                th = srv.engine.live_adapter._titles_thread
                try:
                    self.assertTrue(entered_http.wait(timeout=2.0), "Live poll did not start background title fetch")
                finally:
                    srv.stop()
                # Release slow HTTP response AFTER srv.stop() — it MUST abort before writing to config/!
                release_http.set()
                if th is not None:
                    th.join(timeout=2.0)
                self.assertFalse((cfg_dir / "session_titles_cache.json").exists())
                self.assertFalse((cfg_dir / "session_projects_cache.json").exists())


if __name__ == "__main__":
    unittest.main()
