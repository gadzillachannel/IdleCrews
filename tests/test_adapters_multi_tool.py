"""Unit tests for ClaudeCodeAdapter, CodexCliAdapter, WebhookAdapter & WorldEngine auto-switch."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from idlecrews.adapters.claude_code import ClaudeCodeAdapter
from idlecrews.adapters.codex_cli import CodexCliAdapter
from idlecrews.adapters.webhook import WebhookAdapter
from idlecrews.engine import WorldEngine
from idlecrews.privacy import PrivacyFilter


class MultiToolAdaptersTests(unittest.TestCase):
    def _make_pf(self, mode: str = "safe") -> PrivacyFilter:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        pf = PrivacyFilter(config_path=Path(td.name) / "privacy.json")
        pf.set_mode(mode)
        return pf

    def test_claude_code_jsonl_tool_use_todowrite_and_subagent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "C--Users-Dev-MyApp"
            sub_dir = proj / "sess-abc" / "subagents"
            sub_dir.mkdir(parents=True)
            main_file = proj / "sess-abc.jsonl"
            lines = [
                {
                    "type": "user",
                    "sessionId": "sess-abc",
                    "cwd": "C:\\Users\\Dev\\MyApp",
                    "message": {"role": "user", "content": "Fix auth bug"},
                },
                {
                    "type": "assistant",
                    "sessionId": "sess-abc",
                    "message": {
                        "role": "assistant",
                        "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 2400, "cache_read_input_tokens": 1200, "output_tokens": 350},
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "TodoWrite",
                                "input": {
                                    "todos": [
                                        {"content": "Inspect", "status": "completed"},
                                        {"content": "Patch", "status": "in_progress"},
                                        {"content": "Test", "status": "pending"},
                                    ]
                                },
                            },
                            {"type": "tool_use", "name": "Edit", "input": {"file_path": "auth.py"}},
                        ],
                    },
                },
            ]
            main_file.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

            sub_file = sub_dir / "agent-sub1.jsonl"
            sub_file.write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [{"type": "tool_use", "name": "Grep", "input": {"pattern": "jwt"}}],
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            ad = ClaudeCodeAdapter(projects_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            by_id = {c.id: c for c in crews}
            self.assertIn("claude-sess-abc", by_id)
            cap = by_id["claude-sess-abc"]
            self.assertEqual(cap.zone, "working")
            self.assertEqual(cap.activity, "coding")
            self.assertEqual(cap.project, "MyApp")
            self.assertEqual(cap.context_tokens, 3600)
            self.assertAlmostEqual(cap.progress_pct or 0.0, 1.0 / 3.0, places=2)

            subs = [c for c in crews if c.is_subagent]
            self.assertEqual(len(subs), 1)
            self.assertEqual(subs[0].parent_id, "claude-sess-abc")
            self.assertEqual(subs[0].project, "MyApp")
            self.assertEqual(subs[0].id, "claude-sub-sub1")

            # Verify >512 KB single line skips cleanly without deadlocking subsequent turn_duration!
            huge_line = json.dumps({"type": "user", "blob": "A" * 600_000})
            end_line = json.dumps({"type": "system", "subtype": "turn_duration", "durationMs": 4200})
            with main_file.open("a", encoding="utf-8") as fh:
                fh.write(huge_line + "\n" + end_line + "\n")
            ad._last_discover = 0.0
            crews2, _ = ad.poll()
            cap2 = next(c for c in crews2 if c.id == "claude-sess-abc")
            self.assertEqual(cap2.zone, "ready")
            self.assertGreaterEqual(cap2.tasks_done, 1)

    def test_codex_cli_jsonl_session_and_function_call(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sess_dir = Path(td) / "2026" / "12" / "07"
            sess_dir.mkdir(parents=True)
            f = sess_dir / "rollout-2026-12-07-001.jsonl"
            rows = [
                {"type": "session_meta", "payload": {"id": "codex-01", "cwd": "/home/dev/backend-api"}},
                {"type": "turn_context", "payload": {"model": "o3-mini", "cwd": "/home/dev/backend-api"}},
                {"type": "event_msg", "payload": {"type": "user_message", "text": "Run unit tests"}},
                {
                    "type": "response_item",
                    "payload": {"type": "function_call", "name": "shell_command", "arguments": '{"cmd":"pytest"}'},
                },
            ]
            f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            ad = CodexCliAdapter(sessions_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            c = crews[0]
            self.assertEqual(c.source, "codex_cli")
            self.assertEqual(c.zone, "working")
            self.assertEqual(c.activity, "terminal")
            self.assertEqual(c.project, "backend-api")
            self.assertIn("Run unit tests", c.full_name)

            # Verify >512 KB single line skip + web_search_call + last_token_usage (no double-count of cached)
            huge_line = json.dumps({"type": "response_item", "payload": {"type": "function_call_output", "output": "B" * 600_000}})
            web_line = json.dumps({"type": "response_item", "payload": {"type": "web_search_call"}})
            tok_line = json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 5000, "cached_input_tokens": 3000, "output_tokens": 400},
                        "total_token_usage": {"input_tokens": 25000, "cached_input_tokens": 15000, "output_tokens": 2000},
                    },
                },
            })
            with f.open("a", encoding="utf-8") as fh:
                fh.write(huge_line + "\n" + web_line + "\n" + tok_line + "\n")
            ad._last_discover = 0.0
            crews2, _ = ad.poll()
            self.assertEqual(crews2[0].activity, "web")
            self.assertEqual(crews2[0].context_tokens, 5000)

    def test_webhook_ttl_tasks_done_and_demo_to_live_auto_switch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                eng = WorldEngine(initial_mode="demo", style_path=Path(td) / "config" / "style.json")
                self.assertEqual(eng.mode, "demo")
                res = eng.ingest_event(
                    {
                        "session_id": "cursor-1",
                        "name": "Cursor Agent",
                        "project": "Storefront",
                        "zone": "working",
                        "activity": "coding",
                        "detail": "Editing checkout.ts",
                        "source": "cursor",
                    }
                )
                self.assertTrue(res["ok"])
                self.assertTrue(res.get("switched_to_live"))
                self.assertEqual(eng.mode, "live")

                # Finish -> increments tasks_done and stays visible in ready zone
                eng.ingest_event({"session_id": "cursor-1", "zone": "ready", "activity": "idle"})
                snap = eng.tick()
                found = [c for c in snap.crews if c.id == "cursor-1"]
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].tasks_done, 1)
                self.assertEqual(found[0].zone, "ready")

    def test_webhook_adapter_long_ttl_keeps_slow_build_alive(self) -> None:
        wa = WebhookAdapter(privacy=self._make_pf("safe"))
        self.assertGreaterEqual(wa.default_ttl, 600.0)
        self.assertGreaterEqual(wa.ready_ttl, 1800.0)
        wa.ingest_event({"id": "build-1", "name": "Builder", "zone": "working", "activity": "terminal"})
        # Simulate 5 minutes passing during slow cargo/docker build (TTL is 900s, so 600s still remaining!)
        wa._entries["build-1"].expires_mono -= 300.0
        crews, _ = wa.poll()
        self.assertEqual(len(crews), 1)


if __name__ == "__main__":
    unittest.main()
