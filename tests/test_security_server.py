"""Unit tests for HTTP security invariants (Host check, CSRF Origin, path traversal, --allow-lan guards)."""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idlecrews.engine import WorldEngine
from idlecrews.server import IdleCrewsServer


class SecurityServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self._env_patch = mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": self._td.name})
        self._env_patch.start()
        self.srv = IdleCrewsServer(ui_dir=Path(__file__).resolve().parents[1] / "ui", host="127.0.0.1", port=0, initial_mode="demo")
        self.srv.start_background()
        self.port = int(self.srv._httpd.server_address[1])

    def tearDown(self) -> None:
        self.srv.stop()
        self._env_patch.stop()
        self._td.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        hdrs = dict(headers or {})
        raw = b""
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        resp_hdrs = dict(resp.getheaders())
        conn.close()
        return status, data, resp_hdrs

    def test_rejects_dns_rebinding_host_header(self) -> None:
        st, _, _ = self._req("GET", "/api/state", headers={"Host": "evil.attacker.com"})
        self.assertEqual(st, 403)

    def test_rejects_cross_origin_post_csrf(self) -> None:
        st, _, _ = self._req(
            "POST",
            "/api/mode",
            body={"mode": "live"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

    def test_rejects_path_traversal(self) -> None:
        st, _, _ = self._req("GET", "/../src/idlecrews/server.py")
        self.assertIn(st, (400, 403, 404))

    def test_security_headers_and_detected_tools_endpoint(self) -> None:
        st, data, hdrs = self._req("GET", "/api/detected-tools")
        self.assertEqual(st, 200)
        low_hdrs = {k.lower(): v for k, v in hdrs.items()}
        self.assertEqual(low_hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(low_hdrs.get("x-content-type-options"), "nosniff")
        payload = json.loads(data.decode("utf-8"))
        self.assertTrue(payload.get("ok"))
        self.assertIsInstance(payload.get("tools"), list)

    def test_rejects_non_finite_json_and_wrong_content_type(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        conn.request("POST", "/api/ui-metrics", body=b'{"fps": NaN}', headers={"Content-Type": "application/json"})
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

        conn2 = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        conn2.request("POST", "/api/mode", body=b'{"mode":"demo"}', headers={"Content-Type": "text/plain"})
        self.assertEqual(conn2.getresponse().status, 415)
        conn2.close()

    def test_rejects_cross_site_fetch_headers_and_null_origin(self) -> None:
        st1, _, _ = self._req("POST", "/api/mode", body={"mode": "live"}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(st1, 403)
        st2, _, _ = self._req("POST", "/api/mode", body={"mode": "live"}, headers={"Origin": "null"})
        self.assertEqual(st2, 403)
        st3, _, _ = self._req("POST", "/api/mode", body={"mode": "live"}, headers={"Referer": "https://evil.example/p"})
        self.assertEqual(st3, 403)

    def test_strict_overlay_token_prevents_consent_bypass_and_partial_mutation(self) -> None:
        import sys
        if sys.platform != "win32":
            self.skipTest("Windows overlay test")
        try:
            from idlecrews.overlay_win import WindowsOverlayApp
        except ImportError:
            self.skipTest("optional Windows overlay deps not installed")

        app = WindowsOverlayApp.__new__(WindowsOverlayApp)
        app._overlay_token = "secret-tok-123"
        app.consented = False
        app.auto_blank = False
        app._menu_open = False
        app._menu_seq = 0
        app._drag_lock = __import__("threading").Lock()
        app._state_rev = 1
        app._user_placed = False
        app._away_from_home = False
        app._parked_luma = None
        app.dodge_cursor = False
        app.only_on_ai_apps = False
        app.auto_launch_with_antigravity = False
        app.click_through = False
        app.auto_fit_size = True
        app.width = 660
        app.height = 480
        app._dpr = 1.0
        app.server = self.srv
        app.get_overlay_state = lambda: {"consented": app.consented, "auto_blank": app.auto_blank}
        app._save_config = lambda: None
        app.sync_tray_menu = lambda: None
        app._bump_rev = lambda: None
        app._refresh_surface_luma_async = lambda delay=0.0: None
        app._reset_baselines = lambda: None

        # Omitting token or wrong token MUST fail with ZERO partial mutation of _menu_open!
        r1 = app.handle_settings({"consent_granted": True, "menu_open": True})
        self.assertFalse(r1.get("ok"))
        self.assertFalse(app.consented)
        self.assertFalse(app._menu_open)

        r2 = app.handle_blank_config({"consent_granted": True, "overlay_token": "WRONG"})
        self.assertFalse(r2.get("ok"))
        self.assertFalse(app.consented)

        # Conflicting flags rejected
        r3 = app.handle_settings({"consent_granted": True, "revoke_consent": True, "overlay_token": "secret-tok-123"})
        self.assertFalse(r3.get("ok"))

        # Valid token succeeds
        r4 = app.handle_blank_config({"consent_granted": True, "overlay_token": "secret-tok-123"})
        self.assertTrue(r4.get("ok"))
        self.assertTrue(app.consented)


if __name__ == "__main__":
    unittest.main()
