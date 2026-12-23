"""Regression & unit tests for Batch 2 Hardening (P0-3..P0-6, P1-A1..P1-A8 + Win32 P2)."""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_HAS_WIN_OVERLAY_DEPS = all(
    importlib.util.find_spec(m) is not None for m in ("pystray", "win32gui", "PIL", "psutil")
)


@unittest.skipUnless(
    sys.platform == "win32" and _HAS_WIN_OVERLAY_DEPS,
    "Windows overlay optional dependencies (pystray, pywin32, Pillow, psutil) not installed",
)
class Batch2OverlayHardeningTests(unittest.TestCase):
    def _make_app(self, td: str):
        from idlecrews.overlay_win import WindowsOverlayApp

        with mock.patch.dict(
            os.environ,
            {
                "IDLECREWS_DATA_DIR": td,
                "ANTIGRAVITY_LS_ADDRESS": "",
                "ANTIGRAVITY_CSRF_TOKEN": "",
            },
        ):
            app = WindowsOverlayApp(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="demo")
        return app

    def test_p0_3_quit_always_cleans_proc_and_pid_even_when_already_stopping(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            # Simulate /api/overlay/shutdown setting _stop_ev BEFORE Popen spawned a late child proc
            app._stop_ev.set()
            fake_proc = mock.Mock()
            fake_proc.poll.return_value = None
            app.proc = fake_proc
            app.pid_path.parent.mkdir(parents=True, exist_ok=True)
            app.pid_path.write_text(f'{{"py_pid": {os.getpid()}, "port": 47821}}', encoding="utf-8")

            with mock.patch.object(app, "_kill_overlay_profile_edge_procs") as m_kill:
                app._quit(None)
                fake_proc.terminate.assert_called_once()
                m_kill.assert_called_once()
                self.assertFalse(app.pid_path.exists())

    def test_p0_4_fixed_uid_tray_defers_menu_update_while_popup_open_and_serializes(self) -> None:
        from idlecrews.overlay_win import _FixedUidTrayIcon
        import pystray

        lock = threading.RLock()
        icon = _FixedUidTrayIcon.__new__(_FixedUidTrayIcon)
        icon._running = True
        icon._icon_handle = None
        icon._tray_uid = 0x49444C45
        icon._menu_lock = lock
        icon._popup_depth = 1
        icon._menu_dirty_while_open = False

        with mock.patch.object(pystray.Icon, "_update_menu") as m_super:
            # Deferred while popup open
            icon._update_menu()
            m_super.assert_not_called()
            self.assertTrue(icon._menu_dirty_while_open)

            # Nested re-entrant WM_RBUTTONUP increments depth (1 -> 2 -> 1) and does NOT drop guard early!
            with mock.patch.object(pystray.Icon, "_on_notify", return_value=0):
                icon._on_notify(0, 0x0205)
            self.assertEqual(icon._popup_depth, 1)
            m_super.assert_not_called()

            # Once popup closes (_popup_depth == 0), _update_menu proceeds cleanly under lock
            icon._popup_depth = 0
            icon._update_menu()
            m_super.assert_called_once()

            # When icon is stopped (_running == False), _update_menu is a strict no-op!
            icon._running = False
            icon._update_menu()
            m_super.assert_called_once()

    def test_r1_p1_quit_sets_stop_ev_first_and_releases_menu_lock_before_icon_stop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            stop_ev_was_set = []
            lock_reacquirable_from_other_thread = []

            def _fake_icon_stop():
                stop_ev_was_set.append(app._stop_ev.is_set())
                # Prove _tray_menu_lock is NOT held during icon.stop() by acquiring it from another thread!
                acquired = []
                def _probe():
                    ok = app._tray_menu_lock.acquire(timeout=0.5)
                    acquired.append(ok)
                    if ok:
                        app._tray_menu_lock.release()
                t = threading.Thread(target=_probe)
                t.start()
                t.join(timeout=1.0)
                lock_reacquirable_from_other_thread.append(bool(acquired and acquired[0]))

            fake_icon = mock.Mock()
            fake_icon._menu_hwnd = None
            fake_icon._hwnd = None
            fake_icon.stop.side_effect = _fake_icon_stop
            app._tray = fake_icon

            with mock.patch.object(app, "_kill_overlay_profile_edge_procs"), \
                 mock.patch.object(app.server, "stop"):
                app._quit(fake_icon)

            self.assertEqual(stop_ev_was_set, [True], "_stop_ev was NOT set before icon.stop()!")
            self.assertEqual(lock_reacquirable_from_other_thread, [True], "_tray_menu_lock stayed held across icon.stop()!")

    def test_p0_5_pick_dodge_corner_exposes_tier_and_bounce_skips_disk_fsync(self) -> None:
        from idlecrews.blank_finder import DodgeSpot
        from idlecrews import overlay_win as ow

        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            app.hwnd = 12345
            fake_spot = DodgeSpot(wx=100, wy=100, clutter=0.2, dist_px=150.0, tier=2, used_vision=False)
            with mock.patch.object(ow.win32gui, "IsWindow", return_value=True), \
                 mock.patch.object(ow.win32gui, "GetWindowRect", return_value=(10, 10, 670, 490)), \
                 mock.patch.object(ow.win32api, "MonitorFromWindow", return_value=1), \
                 mock.patch.object(ow.win32api, "GetMonitorInfo", return_value={"Work": (0, 0, 1366, 728)}), \
                 mock.patch.object(ow, "find_best_dodge_spot", return_value=fake_spot):
                res = app._pick_dodge_corner(400, 300)
                self.assertIsNotNone(res)
                self.assertEqual(len(res), 4)
                self.assertEqual(res[3], 2)

            # Actually invoke _bounce_window_to and prove _save_config() is NOT called (zero disk fsync on hot path!)
            app._cur_x, app._cur_y = 10, 10
            app.dodge_cursor = True
            with mock.patch.object(ow.win32gui, "IsWindow", return_value=True), \
                 mock.patch.object(ow.win32gui, "GetWindowRect", return_value=(10, 10, 670, 490)), \
                 mock.patch.object(ow.win32gui, "SetWindowPos"), \
                 mock.patch.object(app, "_save_config") as m_save, \
                 mock.patch.object(ow.time, "sleep"):
                ok_b = app._bounce_window_to(300, 200, work_rect=(0, 0, 1366, 728), require_dodge=True)
                self.assertTrue(ok_b)
                m_save.assert_not_called()

    def test_p1_a1_force_foreground_uses_attach_thread_input(self) -> None:
        from idlecrews import overlay_win as ow

        u32_mock = mock.Mock()
        u32_mock.GetWindowThreadProcessId.side_effect = [101, 202]
        u32_mock.AttachThreadInput.return_value = 1
        k32_mock = mock.Mock()
        k32_mock.GetCurrentThreadId.return_value = 303

        with mock.patch.object(ow.win32gui, "IsWindow", return_value=True), \
             mock.patch.object(ow.win32gui, "GetForegroundWindow", return_value=999), \
             mock.patch.object(ow.win32gui, "BringWindowToTop") as m_top, \
             mock.patch.object(ow.win32gui, "SetForegroundWindow") as m_fg, \
             mock.patch.object(ow.ctypes.windll, "user32", u32_mock), \
             mock.patch.object(ow.ctypes.windll, "kernel32", k32_mock):
            ok = ow._force_foreground_window(1234)
            self.assertTrue(ok)
            m_top.assert_called_once_with(1234)
            m_fg.assert_called_once_with(1234)
            attach_flags = [call[0][2] for call in u32_mock.AttachThreadInput.call_args_list]
            self.assertIn(True, attach_flags, "AttachThreadInput(True) not called!")
            self.assertIn(False, attach_flags, "AttachThreadInput(False) detach not called!")

    def test_p1_a3_resize_window_clamps_large_preset_into_monitor_work(self) -> None:
        from idlecrews import overlay_win as ow

        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            app.hwnd = 5555
            app._cur_x = 1300
            app._cur_y = 650
            app._side_crop = 10
            app._top_crop = 33
            app._bot_crop = 10
            app._dpr = 1.0
            with mock.patch.object(ow.win32gui, "IsWindow", return_value=True), \
                 mock.patch.object(ow.win32api, "MonitorFromWindow", return_value=1), \
                 mock.patch.object(ow.win32api, "GetMonitorInfo", return_value={"Work": (0, 0, 1920, 1032)}), \
                 mock.patch.object(ow.win32gui, "GetWindowRect", return_value=(1300, 650, 1780, 1010)), \
                 mock.patch.object(ow.win32gui, "SetWindowPos") as m_swp, \
                 mock.patch.object(app, "_apply_window_style"):
                app._resize_window(840, 600, save=False)
                # 1300 + 840 > 1920 and 650 + 600 > 1032 -> MUST clamp into Work AND drop SWP_NOMOVE!
                self.assertLessEqual(app._cur_x + app.width - app._side_crop, 1920)
                self.assertLessEqual(app._cur_y + app.height - app._bot_crop, 1032)
                args = m_swp.call_args[0]
                flags = args[6]
                self.assertEqual(flags & ow.win32con.SWP_NOMOVE, 0, "SWP_NOMOVE was NOT dropped when clamping overflow!")

    def test_p1_a5_autofit_respects_dpi_min_w_min_h(self) -> None:
        from PIL import Image
        from idlecrews.blank_finder import find_blank_autofit_in_image

        # 500x400 solid blank image -> fits 380x328 at 100% DPI, MUST return None if 200%-DPI min_w=700, min_h=540!
        img = Image.new("L", (500, 400), color=32)
        spot_100 = find_blank_autofit_in_image(img, 0, 0, min_w=352, min_h=268)
        self.assertIsNotNone(spot_100)
        spot_200 = find_blank_autofit_in_image(img, 0, 0, min_w=700, min_h=540)
        self.assertIsNone(spot_200, "Auto-Fit returned an undersized pocket below DPI-scaled minimum!")

    def test_p1_a6_all_mutators_invalidate_cache_and_wake_poller(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            with mock.patch.object(app, "sync_tray_menu"):
                for fn in (
                    lambda: app._set_language("th"),
                    lambda: app._set_mode("live"),
                    lambda: app._set_privacy("minimal"),
                    lambda: app._set_avatar_style(avatar_theme="astro"),
                    lambda: app._set_ui_theme("dark"),
                ):
                    gen_before = app.server._cache_gen
                    app.server._poll_wake.clear()
                    fn()
                    self.assertGreater(app.server._cache_gen, gen_before)
                    self.assertTrue(app.server._poll_wake.is_set())

    def test_p1_a7_p2_ranked_anchors_cleared_on_empty_and_reset_clears_gray_capture(self) -> None:
        from PIL import Image
        from idlecrews.blank_finder import BlankPersistenceTracker, RankedAnchor

        tr = BlankPersistenceTracker()
        tr._last_gray_capture = (Image.new("L", (64, 64), 30), 0, 0)
        tr.ranked_anchors = [RankedAnchor(1, 10, 10, 400, 300, 0.01, 0.01, 0.01, 0.9, 30.0, "IDE")]

        # P2: reset() MUST purge IDE grayscale capture from RAM!
        tr.reset()
        self.assertIsNone(tr._last_gray_capture)
        self.assertEqual(tr.ranked_anchors, [])

        # P1-A7: When update_ranked_anchors finds chosen == [], stale ranked_anchors MUST be cleared!
        # Feed 4 noisy checkerboard samples so no clean 840x600 anchor fits, then verify stale anchors are wiped!
        noisy = Image.new("L", (1000, 800), 20)
        px = noisy.load()
        for y in range(0, 800, 4):
            for x in range(0, 1000, 4):
                px[x, y] = 240
        for _ in range(4):
            tr.update_from_image(noisy, (0, 0, 1000, 800), None)
        tr.ranked_anchors = [RankedAnchor(1, 10, 10, 400, 300, 0.01, 0.01, 0.01, 0.9, 30.0, "IDE")]
        out = tr.update_ranked_anchors(overlay_w=840, overlay_h=600, auto_fit=False)
        self.assertEqual(out, [])
        self.assertEqual(tr.ranked_anchors, [])

    def test_p1_a8_set_visible_and_heal_never_call_sw_restore(self) -> None:
        from idlecrews import overlay_win as ow

        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            app.hwnd = 7777
            app._is_visible = False
            with mock.patch.object(ow.win32gui, "IsWindow", return_value=True), \
                 mock.patch.object(ow.win32gui, "IsIconic", return_value=True), \
                 mock.patch.object(ow.win32gui, "ShowWindow") as m_show, \
                 mock.patch.object(ow.win32gui, "RedrawWindow"), \
                 mock.patch.object(app, "_swp_set_zorder", return_value=(True, 0)):
                app._set_visible(True, force=True)
                for call in m_show.call_args_list:
                    self.assertNotEqual(call[0][1], ow.win32con.SW_RESTORE, "SW_RESTORE steals focus!")
                self.assertEqual(m_show.call_args_list[0][0][1], ow.win32con.SW_SHOWNOACTIVATE)

                # Also exercise _heal_visibility_anomaly("iconic") and prove zero SW_RESTORE!
                m_show.reset_mock()
                app._heal_visibility_anomaly("iconic", fg_hwnd=0)
                for call in m_show.call_args_list:
                    self.assertNotEqual(call[0][1], ow.win32con.SW_RESTORE, "_heal_visibility_anomaly called SW_RESTORE!")

    def test_p2_overlay_port_zero_syncs_actual_bound_port(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            self.assertEqual(app.port, 0)
            try:
                ok = app._bind_server_with_fallback()
                self.assertTrue(ok)
                self.assertGreater(app.port, 0, "--overlay --port 0 failed to sync actual OS-assigned port!")
                self.assertEqual(app.server.port, app.port)
            finally:
                app.server.stop()

    def test_r1_p1_ranked_anchors_respects_dpi_min_w_min_h(self) -> None:
        from PIL import Image
        from idlecrews.blank_finder import BlankPersistenceTracker

        tr = BlankPersistenceTracker()
        clean = Image.new("L", (1000, 800), 28)
        for _ in range(4):
            tr.update_from_image(clean, (0, 0, 1000, 800), None)
        anchors = tr.update_ranked_anchors(overlay_w=720, overlay_h=560, auto_fit=True, min_w=700, min_h=540)
        self.assertTrue(len(anchors) >= 1)
        for a in anchors:
            self.assertGreaterEqual(a.width, 700, f"Undersized anchor width {a.width} leaked below 200%-DPI min_w!")
            self.assertGreaterEqual(a.height, 540, f"Undersized anchor height {a.height} leaked below 200%-DPI min_h!")

    def test_r1_p2_stale_pagehide_ignored_after_fresh_init(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = self._make_app(td)
            tok = app._overlay_token
            # Fresh page boots (init=True, page_id="pg-new")
            res_init = app.handle_viewport_metrics({"overlay_token": tok, "init": True, "dpr": 1.0, "page_id": "pg-new"})
            self.assertTrue(res_init.get("ok"))
            # User opens menu and focuses rename input
            app.handle_settings({"overlay_token": tok, "menu_open": True, "menu_seq": 1, "input_focus": True})
            self.assertTrue(app._menu_open)
            self.assertTrue(app._input_focus)
            # Delayed pagehide beacon from OLD tab (page_id="pg-old") -> MUST be ignored for BOTH menu_open & input_focus!
            app.handle_settings({"overlay_token": tok, "menu_open": False, "menu_seq": 0, "input_focus": False, "pagehide": True, "page_id": "pg-old"})
            self.assertTrue(app._menu_open, "Delayed pagehide beacon from old tab clobbered fresh menu_open!")
            self.assertTrue(app._input_focus, "Delayed pagehide beacon from old tab clobbered fresh input_focus!")
            # Legitimate pagehide beacon from CURRENT tab (page_id="pg-new") -> MUST clear BOTH menu_open & input_focus!
            app.handle_settings({"overlay_token": tok, "menu_open": False, "menu_seq": 0, "input_focus": False, "pagehide": True, "page_id": "pg-new"})
            self.assertFalse(app._menu_open, "Legitimate current-page pagehide failed to clear menu_open!")
            self.assertFalse(app._input_focus, "Legitimate current-page pagehide failed to clear input_focus!")

    def test_auto_launch_reconciles_against_hooks_json_and_preserves_on_permission_error(self) -> None:
        import json
        from idlecrews import server as srv_mod
        from idlecrews import sync_titles as st_mod

        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "appdata"
            cfg_file = data_dir / "config" / "overlay.json"
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            fake_home = Path(td) / "home"
            hooks_file = fake_home / ".gemini" / "config" / "hooks.json"
            hooks_file.parent.mkdir(parents=True, exist_ok=True)

            # 1) overlay.json=true + empty {} hooks.json -> MUST report False without clobbering overlay.json!
            cfg_file.write_text(json.dumps({"auto_launch_with_antigravity": True, "keep_key": 7}), encoding="utf-8")
            hooks_file.write_text("{}", encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=fake_home):
                app = self._make_app(str(data_dir))
                self.assertFalse(app.auto_launch_with_antigravity)
                self.assertFalse(app.get_overlay_state()["auto_launch_with_antigravity"])
                on_disk = json.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertTrue(on_disk["auto_launch_with_antigravity"], "Boot reconciliation must not clobber overlay.json")
                self.assertEqual(on_disk["keep_key"], 7)

            # 2) overlay.json=true + enabled:false hook -> False
            hooks_file.write_text(json.dumps({"idlecrews-title-sync": {"enabled": False}}), encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=fake_home):
                app_dis = self._make_app(str(data_dir))
                self.assertFalse(app_dis.auto_launch_with_antigravity)
                self.assertFalse(app_dis.get_overlay_state()["auto_launch_with_antigravity"])

            # 3) overlay.json=true + enabled:true hook -> True; then external wipe -> get_overlay_state flips False + bumps rev + syncs tray
            hooks_file.write_text(json.dumps({"idlecrews-title-sync": {"enabled": True}}), encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=fake_home):
                app_ok = self._make_app(str(data_dir))
                self.assertTrue(app_ok.auto_launch_with_antigravity)
                self.assertTrue(app_ok.get_overlay_state()["auto_launch_with_antigravity"])

                # Externally wipe hooks.json while app is running
                hooks_file.write_text("{}", encoding="utf-8")
                rev_before = app_ok._state_rev
                with mock.patch.object(app_ok, "sync_tray_menu") as m_tray:
                    st_after = app_ok.get_overlay_state()
                self.assertFalse(st_after["auto_launch_with_antigravity"])
                self.assertFalse(app_ok.auto_launch_with_antigravity)
                self.assertGreater(app_ok._state_rev, rev_before)
                m_tray.assert_called_once()

                # Tray toggle after external wipe (even before get_overlay_state ran) must reinstall (want=True), not uninstall!
                app_ok.auto_launch_with_antigravity = True
                with mock.patch.object(st_mod, "set_antigravity_hook", return_value=True) as m_set, \
                     mock.patch.object(app_ok, "sync_tray_menu") as m_tray2:
                    app_ok._toggle_auto_launch()
                m_set.assert_called_once_with(True)
                self.assertTrue(app_ok.auto_launch_with_antigravity)
                m_tray2.assert_called_once()

            # 4) Transient PermissionError reading hooks.json -> preserves True and never clobbers overlay.json
            _orig_read_text = Path.read_text

            def _locked_hooks_read(path_self: Path, *args, **kwargs):
                if path_self.name == "hooks.json":
                    raise PermissionError("locked")
                return _orig_read_text(path_self, *args, **kwargs)

            with mock.patch.object(Path, "home", return_value=fake_home), \
                 mock.patch.object(Path, "read_text", autospec=True, side_effect=_locked_hooks_read), \
                 mock.patch.object(srv_mod.time, "sleep"):
                self.assertIsNone(srv_mod.probe_antigravity_hook_installed(hooks_file))
                app_perm = self._make_app(str(data_dir))
                self.assertTrue(app_perm.auto_launch_with_antigravity)
                self.assertTrue(app_perm.get_overlay_state()["auto_launch_with_antigravity"])
                self.assertTrue(json.loads(cfg_file.read_text(encoding="utf-8"))["auto_launch_with_antigravity"])

            # 5) overlay.json=false + enabled:true hook -> stays False
            cfg_file.write_text(json.dumps({"auto_launch_with_antigravity": False}), encoding="utf-8")
            hooks_file.write_text(json.dumps({"idlecrews-title-sync": {"enabled": True}}), encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=fake_home):
                app_off = self._make_app(str(data_dir))
                self.assertFalse(app_off.auto_launch_with_antigravity)
                self.assertFalse(app_off.get_overlay_state()["auto_launch_with_antigravity"])

            # 6) Direct probe boundary checks: missing, directory (Windows PermissionError!), corrupt, bad UTF-8, RecursionError, generic OSError
            self.assertFalse(srv_mod.probe_antigravity_hook_installed(Path(td) / "no_such_hooks.json"))
            dir_target = Path(td) / "hooks_dir"
            dir_target.mkdir()
            with mock.patch.object(srv_mod.time, "sleep") as m_sleep:
                self.assertFalse(srv_mod.probe_antigravity_hook_installed(dir_target))
                m_sleep.assert_not_called()
            bad_json = Path(td) / "bad.json"
            bad_json.write_text("{broken", encoding="utf-8")
            self.assertFalse(srv_mod.probe_antigravity_hook_installed(bad_json))
            bad_utf8 = Path(td) / "bad_utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\xfd")
            self.assertFalse(srv_mod.probe_antigravity_hook_installed(bad_utf8))
            deep_json = Path(td) / "deep.json"
            deep_json.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
            self.assertFalse(srv_mod.probe_antigravity_hook_installed(deep_json))
            with mock.patch.object(Path, "read_text", side_effect=OSError("disk offline")):
                self.assertIsNone(srv_mod.probe_antigravity_hook_installed(hooks_file))


if __name__ == "__main__":
    unittest.main()
