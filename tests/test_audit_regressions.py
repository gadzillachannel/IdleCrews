# SPDX-License-Identifier: GPL-3.0-or-later
"""Comprehensive regression tests covering security, adapter, hook, and layout fixes."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from idlecrews.adapters.antigravity import AntigravityAdapter
from idlecrews.adapters.claude_code import ClaudeCodeAdapter
from idlecrews.adapters.demo import DemoAdapter
from idlecrews.adapters.local_ai import LocalAIAdapter, _parse_ollama_host_port
from idlecrews.adapters.webhook import WebhookAdapter
from idlecrews.blank_finder import BlankPersistenceTracker
from idlecrews.paths import _dir_is_writable
from idlecrews.privacy import EMAIL_RE, HOST_PORT_RE, PrivacyFilter
from idlecrews.server import IdleCrewsServer

ROOT = Path(__file__).resolve().parents[1]


def _load_script_module(rel_path: str, name: str):
    p = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(p))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ServerHardeningRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self._env_patch = mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": self._td.name})
        self._env_patch.start()
        self.srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="demo")
        self.srv.start_background()
        assert self.srv._httpd is not None
        self.port = int(self.srv._httpd.server_address[1])

    def tearDown(self) -> None:
        self.srv.stop()
        self._env_patch.stop()
        self._td.cleanup()

    def test_keepalive_rejected_post_closes_connection_preventing_smuggling(self) -> None:
        """Early-rejected HTTP/1.1 POST must close socket so unread body cannot smuggle a 2nd request."""
        smuggled = (
            "POST /api/privacy HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: 16\r\n"
            "\r\n"
            '{"mode":"full"}'
        ).encode("ascii")
        req1 = (
            "POST /api/mode HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            "Origin: https://evil.example\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(smuggled)}\r\n"
            "Connection: keep-alive\r\n"
            "\r\n"
        ).encode("ascii") + smuggled

        with socket.create_connection(("127.0.0.1", self.port), timeout=3.0) as sock:
            sock.sendall(req1)
            chunks = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
        raw_resp = b"".join(chunks).decode("latin1", errors="replace")
        self.assertTrue(raw_resp.startswith("HTTP/1.1 403"), raw_resp[:200])
        self.assertIn("connection: close", raw_resp.lower())
        # Crucial: smuggled POST /api/privacy MUST NOT have switched privacy mode from safe -> full!
        self.assertEqual(self.srv.engine.privacy.mode, "safe")

    def test_rejects_chunked_transfer_encoding_and_duplicate_content_length(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=3.0) as s1:
            s1.sendall(
                (
                    "POST /api/mode HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    "Content-Type: application/json\r\n"
                    "Transfer-Encoding: chunked\r\n"
                    "\r\n"
                    "0\r\n\r\n"
                ).encode("ascii")
            )
            r1 = s1.recv(4096).decode("latin1", errors="replace")
        self.assertTrue(r1.startswith("HTTP/1.1 501"), r1[:200])

        with socket.create_connection(("127.0.0.1", self.port), timeout=3.0) as s2:
            s2.sendall(
                (
                    "POST /api/mode HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    "Content-Type: application/json\r\n"
                    "Content-Length: 10\r\n"
                    "Content-Length: 15\r\n"
                    "\r\n"
                    '{"mode":"live"}'
                ).encode("ascii")
            )
            r2 = s2.recv(4096).decode("latin1", errors="replace")
        self.assertTrue(r2.startswith("HTTP/1.1 400"), r2[:200])

    def test_explicit_mime_types_and_snapshot_cache_invalidation(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        conn.request("GET", "/engine3d.js")
        resp = conn.getresponse()
        resp.read()
        self.assertEqual(resp.status, 200)
        self.assertIn("javascript", (resp.getheader("Content-Type") or "").lower())
        conn.close()

        # Prime snapshot cache, mutate privacy, and verify immediate visibility without waiting 450ms!
        conn2 = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3.0)
        conn2.request("GET", "/api/state")
        s1 = json.loads(conn2.getresponse().read().decode("utf-8"))
        self.assertEqual(s1["stats"]["privacy_mode"], "safe")
        conn2.request(
            "POST",
            "/api/privacy",
            body=json.dumps({"mode": "minimal"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        r_mut = conn2.getresponse()
        r_mut.read()
        self.assertEqual(r_mut.status, 200)
        conn2.request("GET", "/api/state")
        s2 = json.loads(conn2.getresponse().read().decode("utf-8"))
        self.assertEqual(s2["stats"]["privacy_mode"], "minimal")
        conn2.close()


class PrivacyAndPathsRegressionTests(unittest.TestCase):
    def _make_pf(self, mode: str = "safe") -> PrivacyFilter:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        pf = PrivacyFilter(config_path=Path(td.name) / "privacy.json")
        pf.set_mode(mode)
        return pf

    def test_email_and_host_port_regexes_linear_time_no_redos(self) -> None:
        adversarial = ("a." * 1500) + "!"
        t0 = time.perf_counter()
        EMAIL_RE.sub("[email]", adversarial)
        HOST_PORT_RE.sub("[host]", adversarial)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(dt_ms, 80.0, f"Regex backtracking took {dt_ms:.1f} ms")

    def test_safe_detail_passthrough_blocks_secret_injection_and_allows_local_llm_vram(self) -> None:
        pf = self._make_pf("safe")
        secret = "sk-" + "proj-" + "1234567890abcdef123456"
        # Must NOT pass through injected secret inside parentheses!
        out = pf.sanitize_detail("terminal", f"Running tests ({secret})")
        self.assertNotIn("sk-proj-", out)
        # Valid LocalAIAdapter output with or without VRAM suffix & LM Studio count MUST pass through cleanly!
        self.assertEqual(pf.sanitize_detail("local_ai", "Local LLM loaded (8.5GB)"), "Local LLM loaded (8.5GB)")
        self.assertEqual(pf.sanitize_detail("local_ai", "Local LLM loaded (8.5GB VRAM)"), "Local LLM loaded (8.5GB VRAM)")
        self.assertEqual(pf.sanitize_detail("local_ai", "Local model loaded (1)"), "Local model loaded (1)")
        # >128-char suffix injection must NEVER bypass passthrough!
        long_bypass = "Waiting on " + ("9" * 107) + " subagents " + secret
        self.assertNotIn("sk-proj-", pf.sanitize_detail("waiting", long_bypass))

    def test_camelcase_sensitive_buckets_subagent_gate_and_extra_redaction(self) -> None:
        pf = self._make_pf("safe")
        # CamelCase / plural sensitive topic must be bucketed
        self.assertEqual(pf.sanitize_project("MyPersonalFinance"), "Finance")
        self.assertEqual(pf.sanitize_project("bankAccounts"), "Finance")
        # Subagent under a sensitive project must NOT leak raw title
        sub_name = pf.sanitize_session_name("sub-1", "Payroll Export", is_subagent=True, role="custom", project="MyPersonalFinance")
        self.assertNotIn("Payroll", sub_name)
        # Card number, Thai national ID, and cloud/ssh URIs must be redacted
        pf_full = self._make_pf("full")
        self.assertNotIn("4111", pf_full.sanitize_detail("coding", "Card 4111-2222-3333-4444"))
        self.assertNotIn("1100700123456", pf_full.sanitize_detail("coding", "ID 1-1007-00123-45-6"))
        self.assertNotIn("my-bucket", pf_full.sanitize_detail("coding", "Sync s3://my-bucket/secret.parquet"))
        self.assertNotIn("prod.host", pf_full.sanitize_detail("coding", "Tunnel ssh://root@prod.host/var"))

    def test_thai_safe_trim_preserves_emoji_zwj_and_thai_tone_sara_aa(self) -> None:
        # Tone mark + Sara Aa (\u0e49\u0e32 -> ้า) must not split mid-cluster
        s = "หน้าบ้านสวยมากๆ"
        out = PrivacyFilter._thai_safe_trim(s, 4)
        self.assertLessEqual(len(out), 4)
        self.assertFalse(out[:-1].endswith("\u0e49"))

    def test_paths_dir_is_writable_concurrent_threads_no_collision(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)
            results: list[bool] = []
            lock = threading.Lock()

            def _worker() -> None:
                ok = True
                for _ in range(15):
                    if not _dir_is_writable(target):
                        ok = False
                with lock:
                    results.append(ok)

            threads = [threading.Thread(target=_worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            self.assertEqual(len(results), 8)
            self.assertTrue(all(results))


class AntigravityAndAdaptersRegressionTests(unittest.TestCase):
    def _write_transcript(self, brain: Path, cid: str, lines: list[dict]) -> None:
        t = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    def test_antigravity_long_generic_meta_head_step_index_rollback_and_sqlite_subagent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            cid_cap = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            cid_peer_a = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
            cid_peer_b = "cccccccc-cccc-cccc-cccc-cccccccccccc"
            cid_sub = "dddddddd-dddd-dddd-dddd-dddddddddddd"

            # Create conversation_summaries.db linking cold-started cid_sub -> cid_cap!
            db_path = root / "conversation_summaries.db"
            con = sqlite3.connect(str(db_path))
            con.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, project_id TEXT, "
                "workspace_uris TEXT, parent_conversation_id TEXT, agent_name TEXT)"
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid_cap, "Main Captain", "", "p-1", '["file:///C:/workspace/DemoApp"]', None, None),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid_peer_a, "Peer A", "", "p-1", '["file:///C:/workspace/DemoApp"]', None, None),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid_peer_b, "Peer B", "", "p-2", '["file:///C:/workspace/OtherApp"]', None, None),
            )
            con.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cid_sub, "Research Helper", "", "p-1", '["file:///C:/workspace/DemoApp"]', cid_cap, "research"),
            )
            con.commit()
            con.close()

            # Real 156+ char doubled Created/Completed header before "Showing lines 1 to 10"
            raw_156_meta = (
                "Created At: 2026-12-08T12:00:00.123456Z\n"
                "Completed At: 2026-12-08T12:00:01.123456Z\n"
                "Created At: 2026-12-08T12:00:00.123456Z\n"
                "Completed At: 2026-12-08T12:00:01.123456Z\n"
                "Showing lines 1 to 10 of /path/to/app.py\n"
                "print('hello world')"
            )
            # Initial cold boot with all 4 sessions present
            self._write_transcript(brain, cid_cap, [
                {"type": "USER_INPUT", "step_index": 9, "created_at": now_iso, "content": "<USER_REQUEST>Ask both peers</USER_REQUEST>"},
            ])
            self._write_transcript(brain, cid_peer_a, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Ready A</USER_REQUEST>"},
                {"type": "PLANNER_RESPONSE", "created_at": now_iso, "content": "All set"},
            ])
            self._write_transcript(brain, cid_peer_b, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Ready B</USER_REQUEST>"},
                {"type": "PLANNER_RESPONSE", "created_at": now_iso, "content": "All set"},
            ])
            self._write_transcript(brain, cid_sub, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Inspect code</USER_REQUEST>"},
                {"type": "PLANNER_RESPONSE", "created_at": now_iso, "tool_calls": [{"name": "read_file", "args": {"Path": "a.py"}}]},
            ])

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("full")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain)
                ad.poll()  # Cold boot

                # Live turn: out-of-order GENERIC where tool #2 (step_index=12 -> peer_b) rejects BEFORE tool #1 (step_index=11 -> peer_a) succeeds!
                with (brain / cid_cap / ".system_generated" / "logs" / "transcript.jsonl").open("a", encoding="utf-8") as fh:
                    for ev in (
                        {
                            "type": "PLANNER_RESPONSE",
                            "step_index": 10,
                            "created_at": now_iso,
                            "tool_calls": [
                                {"name": "send_message", "args": {"Recipient": cid_peer_a, "Message": "hi A"}},
                                {"name": "send_message", "args": {"Recipient": cid_peer_b, "Message": "hi B"}},
                            ],
                        },
                        {
                            "type": "GENERIC",
                            "step_index": 12,
                            "status": "ERROR",
                            "created_at": now_iso,
                            "content": "Encountered error in step execution: cross-project messaging is not allowed",
                        },
                        {"type": "GENERIC", "step_index": 11, "created_at": now_iso, "content": raw_156_meta},
                    ):
                        fh.write(json.dumps(ev) + "\n")
                ad._last_discover_at = 0.0
                ad._last_discover_mono = None
                crews, _ = ad.poll()

                by_id = {c.id: c for c in crews}
                # Out-of-order step_index=12 error rolled back ONLY peer_b, keeping peer_a awaiting & awake!
                self.assertIn(cid_peer_a, ad._tracks[cid_cap].awaiting_peers)
                self.assertNotIn(cid_peer_b, ad._tracks[cid_cap].awaiting_peers)
                self.assertEqual(by_id[cid_peer_a].zone, "working")
                self.assertEqual(by_id[cid_peer_a].answering_peer_id, cid_cap)
                self.assertEqual(by_id[cid_peer_b].zone, "ready")
                self.assertIsNone(by_id[cid_peer_b].answering_peer_id)
                # 156+ char raw tool metadata output did NOT poison session title or leak raw Created At header!
                self.assertNotIn("Created At", by_id[cid_cap].name)
                self.assertNotIn("Showing lines", by_id[cid_cap].detail)
                # Cold-started subagent linked via SQLite parent_conversation_id!
                self.assertTrue(by_id[cid_sub].is_subagent)
                self.assertEqual(by_id[cid_sub].parent_id, cid_cap)
                # Server-restart SYSTEM_MESSAGE clears active_subagents cleanly even with >1s whole-second ISO vs mtime skew
                ad._tracks[cid_cap].active_subagents[cid_sub] = time.time()
                ad._tracks[cid_cap].awaiting_peers.clear()
                ad._tracks[cid_cap].turn_text_finished = True
                skewed_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1.5))
                with (brain / cid_cap / ".system_generated" / "logs" / "transcript.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "SYSTEM_MESSAGE",
                        "created_at": skewed_iso,
                        "content": "The previous session terminated because the server restarted. All your subagents and background tasks have been stopped.",
                    }) + "\n")
                ad._last_discover_at = 0.0
                ad._last_discover_mono = None
                crews2, _ = ad.poll()
                by_id2 = {c.id: c for c in crews2}
                self.assertEqual(by_id2[cid_cap].zone, "ready")
                self.assertEqual(by_id2[cid_sub].zone, "ready")
                self.assertEqual(ad._tracks[cid_cap].active_subagents, {})

    def test_claude_code_unicode_line_sep_system_reminder_and_bad_usage_ints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "C--Users-Dev-SafeApp"
            proj.mkdir(parents=True)
            f = proj / "sess-u2028.jsonl"
            # \u2028 inside JSON string must NOT split lines when using split("\n"),
            # <system-reminder> alone must NOT flip ready->working, and malformed tokens must NOT crash!
            rows = [
                {"type": "user", "sessionId": "sess-u2028", "cwd": "C:\\Users\\Dev\\SafeApp", "message": {"role": "user", "content": "Hello\u2028World"}},
                {
                    "type": "assistant",
                    "sessionId": "sess-u2028",
                    "message": {
                        "role": "assistant",
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": "bad", "cache_read_input_tokens": True, "output_tokens": -5},
                        "content": [{"type": "text", "text": "Done!"}],
                    },
                },
                {
                    "type": "user",
                    "sessionId": "sess-u2028",
                    "message": {"role": "user", "content": "<system-reminder>internal note</system-reminder>"},
                },
            ]
            f.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
            pf = PrivacyFilter(config_path=Path(td) / "privacy.json")
            pf.set_mode("full")
            ad = ClaudeCodeAdapter(projects_dir=Path(td), privacy=pf)
            crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].zone, "ready")
            self.assertEqual(crews[0].context_tokens, 0)
            self.assertEqual(crews[0].total_output_tokens, 0)

    def test_local_ai_ollama_unbracketed_ipv6_and_webhook_briefing_decay(self) -> None:
        with mock.patch.dict(os.environ, {"OLLAMA_HOST": "::"}):
            host, port = _parse_ollama_host_port(11434)
            self.assertIn(host, ("::1", "[::1]", "127.0.0.1"))
            self.assertEqual(port, 11434)
        with mock.patch.dict(os.environ, {"OLLAMA_HOST": "::1"}):
            host2, port2 = _parse_ollama_host_port(11434)
            self.assertIn(host2, ("::1", "[::1]", "127.0.0.1"))
            self.assertEqual(port2, 11434)

        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(config_path=Path(td) / "privacy.json")
            pf.set_mode("safe")
            wh = WebhookAdapter(privacy=pf)
            t0 = 2000.0
            wh.ingest_event({
                "id": "wh-b1",
                "name": "Agent B",
                "zone": "briefing",
                "activity": "thinking",
                "context_tokens": True,
                "total_output_tokens": -99,
            }, now=t0)
            c1, _ = wh.poll(now=t0 + 0.5)
            self.assertEqual(c1[0].zone, "briefing")
            self.assertEqual(c1[0].context_tokens, 0)
            self.assertEqual(c1[0].total_output_tokens, 0)
            # After 2.5s, briefing decays cleanly to working!
            c2, _ = wh.poll(now=t0 + 2.5)
            self.assertEqual(c2[0].zone, "working")

            demo = DemoAdapter(privacy=pf)
            demo.trigger_action("huddle", now=t0)
            self.assertIsNotNone(demo._manual_huddle_stage)
            demo.reset(now=t0 + 1.0)
            self.assertIsNone(demo._manual_huddle_stage)

    def test_hooks_reject_pythonw_and_preserve_sibling_matcher_hooks(self) -> None:
        cc = _load_script_module("examples/claude_code_hook.py", "_test_cc_hook")
        cur = _load_script_module("examples/cursor_hook.py", "_test_cur_hook")
        with tempfile.TemporaryDirectory() as td:
            fake_pyw = Path(td) / "pythonw.exe"
            fake_pyw.write_bytes(b"MZ" + b"\x00" * 64)
            self.assertFalse(cc._is_real_python_exe(str(fake_pyw)))
            self.assertFalse(cur._is_real_python_exe(str(fake_pyw)))

            # Sibling user hook inside the SAME matcher group must survive --uninstall!
            settings = Path(td) / "settings.json"
            settings.write_text(json.dumps({
                "hooks": {
                    "PreToolUse": [{
                        "matcher": ".*",
                        "hooks": [
                            {"type": "command", "command": "echo keep-me"},
                            {"type": "command", "command": 'python -S "C:/workspace/claude_code_hook.py"'},
                        ],
                    }]
                }
            }), encoding="utf-8")
            rc = cc.main(["--uninstall", "--settings", str(settings)])
            self.assertEqual(rc, 0)
            out_cfg = json.loads(settings.read_text(encoding="utf-8"))
            cmds = [h["command"] for g in out_cfg["hooks"]["PreToolUse"] for h in g.get("hooks", [])]
            self.assertEqual(cmds, ["echo keep-me"])

            # Verify _fast_post_json reads full >512B security-header + JSON body response from real IdleCrewsServer!
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.start_background()
                try:
                    assert srv._httpd is not None
                    port = int(srv._httpd.server_address[1])
                    body = json.dumps({"id": "hook-test-1", "name": "Hook", "activity": "coding"}).encode("utf-8")
                    self.assertTrue(cc._fast_post_json("127.0.0.1", port, "/api/event", body, timeout=1.0))
                    self.assertTrue(cur._fast_post_json("127.0.0.1", port, "/api/event", body, timeout=1.0))
                finally:
                    srv.stop()

    def test_post_api_event_never_stalls_behind_slow_adapter_tick(self) -> None:
        """POST /api/event must succeed within real 0.25s hook timeout even while poller holds srv._lock AND cold psutil takes >1s."""
        import threading

        cc = _load_script_module("examples/claude_code_hook.py", "_test_cc_hook_lock")
        cur = _load_script_module("examples/cursor_hook.py", "_test_cur_hook_lock")
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                poll_entered = threading.Event()
                release_poll = threading.Event()
                block_next = [False]

                def _slow_poll(_now=None):
                    if block_next[0]:
                        block_next[0] = False
                        poll_entered.set()
                        release_poll.wait(timeout=2.0)
                    return ([], [])

                empty = mock.Mock()
                empty.poll.return_value = ([], [])
                srv.engine.live_adapter = mock.Mock()
                srv.engine.live_adapter.poll.side_effect = _slow_poll
                srv.engine.claude_code_adapter = empty
                srv.engine.codex_cli_adapter = empty
                srv.engine.lmstudio_chat_adapter = empty
                srv.engine.local_ai_adapter = empty

                # Simulate slow cold Windows psutil (~1.2s) — MUST NOT run synchronously on POST /api/event!
                def _slow_psutil():
                    time.sleep(1.2)
                    return True

                srv.engine.webhook_adapter._is_cursor_process_running = _slow_psutil  # type: ignore[method-assign]

                srv.start_background()
                try:
                    assert srv._httpd is not None
                    port = int(srv._httpd.server_address[1])
                    # Trigger a slow background tick that holds srv._lock until released
                    block_next[0] = True
                    srv._poll_wake.set()
                    self.assertTrue(poll_entered.wait(timeout=2.0), "Background poller did not enter slow tick")

                    # While srv._lock is held AND source='cursor', real 0.25s hook POSTs MUST complete immediately!
                    t0 = time.perf_counter()
                    body1 = json.dumps({"id": "fast-hook-1", "source": "cursor", "name": "Cursor", "activity": "coding"}).encode("utf-8")
                    body2 = json.dumps({"id": "fast-hook-2", "source": "claude_code", "name": "Claude", "activity": "reading"}).encode("utf-8")
                    self.assertTrue(cc._fast_post_json("127.0.0.1", port, "/api/event", body1, timeout=0.25))
                    self.assertTrue(cur._fast_post_json("127.0.0.1", port, "/api/event", body2, timeout=0.25))
                    elapsed = time.perf_counter() - t0
                    self.assertLess(elapsed, 0.45, f"POST /api/event stalled behind srv._lock or psutil ({elapsed:.2f}s)")
                finally:
                    release_poll.set()
                    srv.stop()

                crews, _ = srv.engine.webhook_adapter.poll(now=time.time())
                ids = {c.id for c in crews}
                self.assertIn("fast-hook-1", ids)
                self.assertIn("fast-hook-2", ids)

                # P1-4 TOCTOU regression: seed cursor-old FIRST, then set miss=1 so poll() genuinely approaches miss #2!
                wh = WebhookAdapter(privacy=PrivacyFilter(Path(td) / "p2.json"))
                wh.ingest_event({"id": "cursor-old", "source": "cursor", "zone": "working"})
                wh._cursor_proc_seen = True
                wh._cursor_proc_miss = 1
                wh._last_cursor_proc_check = -10.0

                def _race_psutil():
                    # While poll() probes outside lock, Cursor relaunches and sends a fresh hook event!
                    wh.ingest_event({"id": "cursor-relaunch", "source": "cursor", "zone": "working"})
                    return False

                wh._is_cursor_process_running = _race_psutil  # type: ignore[method-assign]
                race_crews, _ = wh.poll()
                self.assertIn("cursor-relaunch", {c.id for c in race_crews}, "Stale psutil miss #2 deleted fresh relaunched Cursor!")
                self.assertEqual(wh._cursor_proc_miss, 0, "Fresh Cursor relaunch did not suppress miss strike!")

                # P2-1: Demo -> Live wake-up via ingest_event preserves peer_to handoff pulse
                from idlecrews.engine import WorldEngine

                eng_wake = WorldEngine(initial_mode="demo")
                eng_wake.ingest_event({"id": "wake-cap", "name": "Wake", "activity": "communicating", "peer_to": "ARCHIVE"})
                self.assertEqual(eng_wake.mode, "live")
                _, wake_pulses = eng_wake.webhook_adapter.poll(now=time.time())
                self.assertTrue(any(p.from_id == "wake-cap" and p.to_id == "ARCHIVE" for p in wake_pulses))

    def test_antigravity_large_brain_sqlite_discovery_captains_new_dirs_and_fallbacks(self) -> None:
        """SQLite-indexed discovery on >128 brain folders finds Captains & '0001-01-01' running sessions, survives racy-clean ticks, retains warm cache on lock, and falls back on non-UTC/empty DB."""
        import sqlite3
        from datetime import datetime, timezone

        with tempfile.TemporaryDirectory() as td:
            app_root = Path(td) / "antigravity"
            brain = app_root / "brain"
            brain.mkdir(parents=True)
            db_path = app_root / "conversation_summaries.db"
            now = time.time()

            def _make_uuid(n: int) -> str:
                return f"11111111-1111-4111-8111-{n:012d}"

            # Seed 161 UUID folders (>128 threshold): 2 recent Captains + 1 live '0001-01-01' running session + 150 subagents + 8 ancient
            cap_ids = [_make_uuid(1), _make_uuid(2)]
            running_zero_ts_id = _make_uuid(3)
            sub_ids = [_make_uuid(100 + i) for i in range(150)]
            old_ids = [_make_uuid(900 + i) for i in range(8)]

            def _write_tx(cid: str, mtime: float) -> Path:
                tx = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                tx.parent.mkdir(parents=True, exist_ok=True)
                tx.write_text('{"type":"USER_INPUT","content":"<USER_REQUEST>hi</USER_REQUEST>"}\n', encoding="utf-8")
                os.utime(tx, (mtime, mtime))
                return tx

            for cid in cap_ids:
                _write_tx(cid, now - 600.0)
            _write_tx(running_zero_ts_id, now - 1.0)
            for cid in sub_ids:
                _write_tx(cid, now - 30.0)
            for cid in old_ids:
                _write_tx(cid, now - 86400.0 * 7)

            conn = sqlite3.connect(str(db_path))
            try:
                # Match real Antigravity schema: DATETIME NOT NULL (NUMERIC affinity!) + status + not_fully_idle
                conn.execute(
                    "CREATE TABLE conversation_summaries ("
                    "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, project_id TEXT, "
                    "workspace_uris TEXT, parent_conversation_id TEXT, agent_name TEXT, "
                    "last_modified_time DATETIME NOT NULL, status TEXT, not_fully_idle INTEGER)"
                )
                cap_iso = datetime.fromtimestamp(now - 600.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
                sub_iso = datetime.fromtimestamp(now - 30.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
                old_iso = datetime.fromtimestamp(now - 86400.0 * 7, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")
                for cid in cap_ids:
                    conn.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)", (cid, "Cap", "", "", "", "", "", cap_iso, "CASCADE_RUN_STATUS_IDLE", 0))
                # P0-1: Real live running session has zero timestamp '0001-01-01 00:00:00+00:00'
                conn.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)", (running_zero_ts_id, "", "", "", "", "", "", "0001-01-01 00:00:00+00:00", "CASCADE_RUN_STATUS_RUNNING", 1))
                for cid in sub_ids:
                    conn.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)", (cid, "", "", "", "", "", "research", sub_iso, "CASCADE_RUN_STATUS_IDLE", 0))
                for cid in old_ids:
                    conn.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)", (cid, "Old", "", "", "", "", "", old_iso, "CASCADE_RUN_STATUS_IDLE", 0))
                conn.commit()
            finally:
                conn.close()

            pf = PrivacyFilter(Path(td) / "privacy.json")
            ad = AntigravityAdapter(privacy=pf, brain_dirs=[brain], max_sessions=200)
            found = {cid for cid, _, _, _ in ad._discover_recent(now, use_mono=False)}
            self.assertIn(cap_ids[0], found, "Recent Captain #1 starved out of SQLite discovery by subagent burst!")
            self.assertIn(cap_ids[1], found, "Recent Captain #2 starved out of SQLite discovery by subagent burst!")
            self.assertIn(running_zero_ts_id, found, "P0-1: Running session with '0001-01-01' last_modified_time was dropped!")
            self.assertNotIn(old_ids[0], found)

            # P1-1: Same-tick brand-new UUID folder created WITHOUT fake os.utime(brain) MUST still be discovered via racy-clean guard!
            new_cid = _make_uuid(7777)
            _write_tx(new_cid, now - 1.0)
            ad._last_discover_at = 0.0
            found2 = {cid for cid, _, _, _ in ad._discover_recent(now + 1.0, use_mono=False)}
            self.assertIn(new_cid, found2, "P1-1: Same-tick pre-DB new UUID folder missed by _discover_recent!")

            # P1-2: Transient OperationalError MUST fail-open to warm _db_recent_cache (NOT return None / trigger full scan!)
            ad._db_recent_sig.clear()
            with mock.patch("idlecrews.adapters.antigravity.sqlite3.connect", side_effect=sqlite3.OperationalError("database is locked")) as mock_conn:
                warm_cids = ad._query_recent_db_cids(app_root, now - 1800.0, now - 360.0)
                mock_conn.assert_called()
                self.assertIsNotNone(warm_cids, "P1-2: Transient SQLite lock discarded warm cache!")
                self.assertIn(cap_ids[0], warm_cids)  # type: ignore[arg-type]

            # P1-3: Non-UTC timezone offset (e.g. -08:00) MUST reject SQLite fast path & fall back cleanly to full dir scan!
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("UPDATE conversation_summaries SET last_modified_time = '2026-12-13 04:30:00-08:00'")
                conn.commit()
            finally:
                conn.close()
            ad._db_recent_sig.clear()
            ad._db_recent_cache.clear()
            self.assertIsNone(ad._query_recent_db_cids(app_root, now - 1800.0, now - 360.0))
            ad._last_discover_at = 0.0
            ad._recent_cache.clear()
            found_non_utc = {cid for cid, _, _, _ in ad._discover_recent(now + 2.0, use_mono=False)}
            self.assertIn(cap_ids[0], found_non_utc, "P1-3: Non-UTC DB did not fall back to full directory scan!")

            # Empty DB (0 rows) MUST fall back cleanly to full directory scan!
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("DELETE FROM conversation_summaries")
                conn.commit()
            finally:
                conn.close()
            ad._db_recent_sig.clear()
            ad._db_recent_cache.clear()
            ad._last_discover_at = 0.0
            ad._recent_cache.clear()
            found3 = {cid for cid, _, _, _ in ad._discover_recent(now + 3.0, use_mono=False)}
            self.assertIn(cap_ids[0], found3, "Empty DB did not fall back to full directory scan!")


class BlankFinderAndPackagingRegressionTests(unittest.TestCase):
    def test_blank_tracker_prevents_cumulative_origin_drift_and_oversized_box(self) -> None:
        tr = BlankPersistenceTracker()
        tr._ensure_grid((100, 100, 1100, 900))
        tr.samples = 5
        # Small 10px nudge keeps grid
        tr._ensure_grid((110, 100, 1110, 900))
        self.assertEqual(tr.samples, 5)
        # Another 10px nudge (total 20px > 16px from _grid_origin_sig!) MUST reset grid (zero cumulative drift!)
        tr._ensure_grid((120, 100, 1120, 900))
        self.assertEqual(tr.samples, 0)

        # Oversized overlay relative to tiny host window must return None cleanly
        tr._ensure_grid((0, 0, 300, 260))
        tr.samples = 5
        self.assertIsNone(tr.pick_persistent_spot(overlay_w=500, overlay_h=400, min_samples=1, force_move=True))

    def test_build_web_demo_refuses_repo_root_deletion(self) -> None:
        bwd = _load_script_module("scripts/build_web_demo.py", "_test_bwd")
        with self.assertRaises(ValueError):
            bwd.build_web_demo(ROOT)

    def test_overlay_anti_freeze_flags_and_show_window_wake(self) -> None:
        src = (ROOT / "src" / "idlecrews" / "overlay_win.py").read_text(encoding="utf-8")
        for flag in (
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "CalculateNativeWinOcclusion",
            "msEdgeSleepingTabs",
            "IntensiveWakeUpThrottling",
        ):
            self.assertIn(flag, src)
        # _set_visible(True) and Step C reassert must emit SW_SHOWNOACTIVATE + RedrawWindow unconditionally
        set_vis_idx = src.index("def _set_visible(")
        set_vis_body = src[set_vis_idx : set_vis_idx + 1200]
        self.assertIn("SW_SHOWNOACTIVATE", set_vis_body)
        self.assertIn("RedrawWindow", set_vis_body)
        self.assertLess(set_vis_body.index("SW_SHOWNOACTIVATE"), set_vis_body.index("_swp_set_zorder"))

        step_c_idx = src.index("# Step C:")
        step_c_end = src.index('step = "C_hide_noact_cycle"', step_c_idx)
        step_c_body = src[step_c_idx:step_c_end]
        self.assertIn("SW_SHOWNOACTIVATE", step_c_body)
        self.assertIn("RedrawWindow", step_c_body)
        self.assertLess(step_c_body.index("SW_SHOWNOACTIVATE"), step_c_body.index("_swp_set_zorder"))

        # Behavioral test for sync_titles._should_skip_headless_agy_host()
        import idlecrews.sync_titles as st_mod

        # Headless background bots / scheduled services invoking agy.exe -> skip!
        self.assertTrue(st_mod._should_skip_headless_agy_host("agy.exe", ["python.exe", "cmd.exe", "agy.exe", "pythonw.exe", "explorer.exe"]))
        self.assertTrue(st_mod._should_skip_headless_agy_host("agy.exe", ["python.exe", "agy.exe", "svchost.exe", "services.exe"]))
        # Win11 interactive WindowsTerminal.exe (DCOM-launched under svchost.exe) -> allow!
        self.assertFalse(st_mod._should_skip_headless_agy_host("agy.exe", ["python.exe", "agy.exe", "pwsh.exe", "windowsterminal.exe", "svchost.exe"]))
        # Real GUI Antigravity.exe -> always allow!
        self.assertFalse(st_mod._should_skip_headless_agy_host("antigravity.exe", ["python.exe", "cmd.exe", "language_server.exe", "antigravity.exe", "explorer.exe"]))

    def test_crowded_lounge_flank_entry_and_exit_routing(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node runtime not available")
        js = r"""
const fs = require("fs");
const vm = require("vm");
const ctx = {
  window: {}, performance: { now: () => 0 }, document: { hidden: false },
  console, Math, Map, Set, Array, Object, Number, String, Boolean, RegExp, Date, JSON,
};
ctx.window = ctx;
vm.createContext(ctx);
for (const f of [
  "ui/i18n.js", "ui/stage/primitives.js", "ui/stage/world_scenery.js",
  "ui/stage/holo_fx.js", "ui/stage/crew_poses.js", "ui/stage/crew_renderer.js",
  "ui/stage/labels_ui.js", "ui/engine3d.js",
]) {
  vm.runInContext(fs.readFileSync(f, "utf8"), ctx, { filename: f });
}
const fakeCanvas = {
  width: 640, height: 480, getContext: () => ({}),
  getBoundingClientRect: () => ({ width: 640, height: 480 }),
  addEventListener: () => {}, style: {},
};
const makeSnap = (zones) => ({
  mode: "live", timestamp: 10000, stats: { privacy_mode: "balanced" }, pulses: [],
  crews: zones.map((z, i) => ({
    id: "c" + i, name: "Crew " + i, project: i < 6 ? ("Proj" + (i % 4)) : "",
    zone: z, activity: z === "working" ? "coding" : "idle", detail: "",
    color_index: i, is_subagent: false, updated_at: 9995,
  })),
});
const eng = new ctx.IdleCrewsStage(fakeCanvas);
eng.setState(makeSnap(["ready","ready","ready","ready","ready","ready","ready","ready","ready","working"]));
for (let i = 0; i < 9; i++) {
  eng.acknowledgeCrew("c" + i);
  for (let t = 0; t < 240; t++) eng.update(0.033);
}
for (let i = 0; i < 9; i++) {
  const c = eng.crews.find((x) => x.id === "c" + i);
  const v = eng.visuals.get("c" + i);
  const lh = eng._getLoungeSpot(c);
  if (Math.hypot(v.x - lh.x, v.z - lh.z) > 0.12 || v.sitT <= 0.85 || v.moving) {
    throw new Error("ENTRY_FAIL c" + i + " slot=" + v.loungeSlot);
  }
}
for (const wi of [0, 5, 6, 7, 8]) {
  const zones = Array(10).fill("ready");
  zones[9] = "working";
  zones[wi] = "working";
  eng.setState(makeSnap(zones));
  for (let t = 0; t < 300; t++) eng.update(0.033);
  const c = eng.crews.find((x) => x.id === "c" + wi);
  const v = eng.visuals.get("c" + wi);
  const h = eng._getHome(c);
  if (Math.hypot(v.x - h.x, v.z - h.z) > 0.12 || v.moving || v.z >= 0) {
    throw new Error("EXIT_FAIL c" + wi);
  }
  zones[wi] = "ready";
  eng.setState(makeSnap(zones));
  eng.acknowledgeCrew("c" + wi);
  for (let t = 0; t < 300; t++) eng.update(0.033);
  const lh = eng._getLoungeSpot(eng.crews.find((x) => x.id === "c" + wi));
  if (Math.hypot(v.x - lh.x, v.z - lh.z) > 0.12 || v.sitT <= 0.85) {
    throw new Error("REENTRY_FAIL c" + wi);
  }
}
// Extreme packed-crowd test (15 simultaneous loungers): progressive squeeze-through guarantees 0 deadlocks!
const eng15 = new ctx.IdleCrewsStage(fakeCanvas);
eng15.setState(makeSnap(Array(15).fill("ready")));
for (let i = 0; i < 15; i++) {
  eng15.acknowledgeCrew("c" + i);
  for (let t = 0; t < 240; t++) eng15.update(0.033);
}
let sawSqueeze = false;
for (const wi of [0, 5, 6, 9, 10]) {
  const z = Array(15).fill("ready");
  z[wi] = "working";
  eng15.setState(makeSnap(z));
  for (let t = 0; t < 320; t++) {
    eng15.update(0.033);
    if ((eng15.visuals.get("c" + wi).squeezeT || 0) > 0.2) sawSqueeze = true;
  }
  const v = eng15.visuals.get("c" + wi);
  const h = eng15._getHome(eng15.crews[wi]);
  if (Math.hypot(v.x - h.x, v.z - h.z) > 0.15) throw new Error("PACKED15_EXIT_FAIL c" + wi);
  z[wi] = "ready";
  eng15.setState(makeSnap(z));
  eng15.acknowledgeCrew("c" + wi);
  for (let t = 0; t < 340; t++) {
    eng15.update(0.033);
    if ((eng15.visuals.get("c" + wi).squeezeT || 0) > 0.2) sawSqueeze = true;
  }
  const lh = eng15._getLoungeSpot(eng15.crews[wi]);
  if (Math.hypot(v.x - lh.x, v.z - lh.z) > 0.15 || v.sitT <= 0.85) {
    throw new Error("PACKED15_REENTRY_FAIL c" + wi);
  }
}
if (!sawSqueeze) throw new Error("Expected progressive squeeze-through to engage in 15-lounger crowd");
"""
        proc = subprocess.run(
            [node, "-e", js],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Node lounge routing test failed:\n{proc.stderr}\n{proc.stdout}")

    def test_macos_ps_antigravity_app_bundle_and_sighup_guard(self) -> None:
        from idlecrews import sync_titles

        fake_ps = (
            "  101     1 Mon Dec  9 10:00:00 2026 /Applications/Antigravity.app/Contents/MacOS/Electron\n"
            "  202   101 Mon Dec  9 10:00:01 2026 /Applications/Antigravity.app/Contents/Resources/app/language_server_macos_x64\n"
            "  303   202 Mon Dec  9 10:00:02 2026 /bin/sh\n"
        )
        with mock.patch.object(sync_titles.sys, "platform", "darwin"), \
             mock.patch.dict(os.environ, {"ANTIGRAVITY_LS_ADDRESS": ""}, clear=False), \
             mock.patch.object(sync_titles.os, "getppid", return_value=303), \
             mock.patch("subprocess.check_output", return_value=fake_ps):
            inst = sync_titles._get_hook_host_instance_id()
        self.assertTrue(inst.startswith("posix:antigravity:101:"), f"Expected macOS bundle match, got {inst!r}")

        # Verify __main__.py honors SIG_IGN (nohup safety) before installing SIGHUP shutdown handler
        main_src = (ROOT / "src" / "idlecrews" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn('hasattr(signal, "SIGHUP")', main_src)
        self.assertIn("signal.getsignal(signal.SIGHUP) != signal.SIG_IGN", main_src)

    def test_win_tray_icon_sets_explicit_nonzero_uid(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows-only pystray uID test")
        try:
            from idlecrews import overlay_win
            from pystray._util import win32 as ps_win32  # type: ignore
        except ImportError:
            self.skipTest("pystray/pywin32 not installed")

        captured = []

        def _fake_notify(code, data):
            captured.append((code, int(data.uID), int(data.uFlags)))

        icon = overlay_win._FixedUidTrayIcon("IdleCrewsTest")
        icon._hwnd = 12345
        with mock.patch.object(ps_win32, "Shell_NotifyIcon", side_effect=_fake_notify):
            icon._message(ps_win32.NIM_ADD, ps_win32.NIF_TIP, szTip="IdleCrews")
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][1], overlay_win._TRAY_ICON_UID_OVERLAY)
        self.assertNotEqual(captured[0][1], 0)


if __name__ == "__main__":
    unittest.main()
