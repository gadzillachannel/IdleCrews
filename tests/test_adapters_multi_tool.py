"""Unit tests for ClaudeCodeAdapter, CodexCliAdapter, WebhookAdapter & WorldEngine auto-switch."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from idlecrews.adapters.claude_code import ClaudeCodeAdapter
from idlecrews.adapters.codex_cli import CodexCliAdapter
from idlecrews.adapters.lmstudio_chat import LMStudioChatAdapter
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
            today = datetime.now().date()
            sess_dir = Path(td) / f"{today.year:04d}" / f"{today.month:02d}" / f"{today.day:02d}"
            sess_dir.mkdir(parents=True)
            f = sess_dir / f"rollout-{today.isoformat()}-001.jsonl"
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
            with mock.patch.dict(
                os.environ,
                {"IDLECREWS_DATA_DIR": td, "ANTIGRAVITY_LS_ADDRESS": "", "ANTIGRAVITY_CSRF_TOKEN": ""},
            ):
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

    def test_claude_interrupt_taskcreate_meta_and_utility_sidechain_filter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "C--workspace-DemoApp"
            sub_dir = proj / "sess-int" / "subagents"
            sub_dir.mkdir(parents=True)
            main_f = proj / "sess-int.jsonl"
            rows = [
                {"type": "user", "cwd": "C:\\workspace\\DemoApp", "message": {"role": "user", "content": "Refactor router"}},
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "tool_use", "id": "t1", "name": "TaskCreate", "input": {"taskId": "1", "subject": "Edit"}},
                            {"type": "tool_use", "id": "t2", "name": "TaskCreate", "input": {"taskId": "2", "subject": "Test"}},
                            {"type": "tool_use", "id": "t3", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}},
                        ],
                    },
                },
            ]
            main_f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            # Real subagent with .meta.json + internal utility sidechain that MUST be ignored
            (sub_dir / "agent-real1.jsonl").write_text(
                json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Grep"}]}}) + "\n",
                encoding="utf-8",
            )
            (sub_dir / "agent-real1.meta.json").write_text(json.dumps({"agentType": "Explore"}), encoding="utf-8")
            (sub_dir / "agent-acompact-999.jsonl").write_text(
                json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "compact"}]}}) + "\n",
                encoding="utf-8",
            )

            ad = ClaudeCodeAdapter(projects_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            by_id = {c.id: c for c in crews}
            self.assertAlmostEqual(by_id["claude-sess-int"].progress_pct or 0.0, 0.5, places=2)
            self.assertIn("claude-sub-real1", by_id)
            self.assertEqual(by_id["claude-sub-real1"].name, "Explore")
            self.assertNotIn("claude-sub-acompact-999", by_id)

            # User presses Esc -> [Request interrupted by user] MUST return to ready without bumping tasks_done!
            with main_f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "user", "message": {"role": "user", "content": "[Request interrupted by user]"}}) + "\n")
            crews2, _ = ad.poll()
            cap2 = next(c for c in crews2 if c.id == "claude-sess-int")
            self.assertEqual(cap2.zone, "ready")
            self.assertEqual(cap2.tasks_done, 0)
            self.assertNotIn("interrupted", cap2.name.lower())

    def test_codex_subagent_tree_and_approval_wait(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            today = Path(td) / time.strftime("%Y") / time.strftime("%m") / time.strftime("%d")
            today.mkdir(parents=True)
            parent_f = today / "rollout-parent.jsonl"
            sub_f = today / "rollout-sub.jsonl"
            parent_f.write_text(
                "\n".join(
                    json.dumps(x)
                    for x in (
                        {"type": "session_meta", "payload": {"id": "thr-parent-1", "cwd": "/repo/ShopApp"}},
                        {"type": "event_msg", "payload": {"type": "user_message", "message": "Audit checkout"}},
                        {"type": "event_msg", "payload": {"type": "exec_approval_request"}},
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            sub_f.write_text(
                "\n".join(
                    json.dumps(x)
                    for x in (
                        {
                            "type": "session_meta",
                            "payload": {
                                "id": "thr-sub-1",
                                "cwd": "/repo/ShopApp",
                                "source": {"subagent": {"thread_spawn": {"parent_thread_id": "thr-parent-1", "agent_role": "Explorer"}}},
                            },
                        },
                        {"type": "event_msg", "payload": {"type": "task_started"}},
                    )
                )
                + "\n",
                encoding="utf-8",
            )
            ad = CodexCliAdapter(sessions_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            caps = [c for c in crews if not c.is_subagent]
            subs = [c for c in crews if c.is_subagent]
            self.assertEqual(len(caps), 1)
            self.assertEqual(caps[0].activity, "waiting")
            self.assertEqual(len(subs), 1)
            self.assertEqual(subs[0].parent_id, caps[0].id)
            self.assertEqual(subs[0].name, "Explorer")

    def test_webhook_retire_children_and_remove_suppresses_native_resurrection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wa = WebhookAdapter(privacy=self._make_pf("safe"))
            wa.ingest_event({"id": "cursor-c1", "name": "Cursor · App", "zone": "working", "activity": "coding"})
            wa.ingest_event({"id": "cursor-sub-s1", "parent_id": "cursor-c1", "is_subagent": True, "name": "Explore", "zone": "working"})
            # subagentStop without subagent_id -> retire_children_of cleans up child subagent immediately!
            res = wa.ingest_event({"retire_children_of": "cursor-c1"})
            self.assertTrue(res["ok"])
            self.assertEqual(res["retired_children"], 1)
            crews, _ = wa.poll()
            self.assertEqual([c.id for c in crews], ["cursor-c1"])
            # Tombstone check suppresses immediate resurrection of stale native track
            now_t = time.time()
            self.assertTrue(wa.is_recently_removed("cursor-sub-s1", now_t - 1.0, now=now_t))
            self.assertFalse(wa.is_recently_removed("cursor-sub-s1", now_t + 5.0, now=now_t))

    def test_lmstudio_chat_adapter_working_to_ready_on_enter_and_finish(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conv_f = Path(td) / "1796916688919.conversation.json"
            now_ms = int(time.time() * 1000)
            # 1) User just pressed Enter -> userLastMessagedAt > assistantLastMessagedAt -> walks to LOCAL AI station!
            conv_f.write_text(
                json.dumps({
                    "name": "Robot poem",
                    "tokenCount": 640,
                    "lastUsedModel": {"identifier": "google/gemma-4-e4b"},
                    "userLastMessagedAt": now_ms - 5000,
                    "assistantLastMessagedAt": now_ms - 60000,
                }),
                encoding="utf-8",
            )
            ad = LMStudioChatAdapter(conversations_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].source, "lmstudio")
            self.assertEqual(crews[0].zone, "working")
            self.assertEqual(crews[0].activity, "local_ai")
            self.assertEqual(crews[0].model, "gemma-4-e4b")
            self.assertEqual(crews[0].context_tokens, 640)

            # 2) Generation completes -> assistantLastMessagedAt >= userLastMessagedAt -> returns to HUB & increments tasks_done!
            conv_f.write_text(
                json.dumps({
                    "name": "Robot poem",
                    "tokenCount": 1321,
                    "lastUsedModel": {"identifier": "google/gemma-4-e4b"},
                    "userLastMessagedAt": now_ms - 5000,
                    "assistantLastMessagedAt": now_ms - 1000,
                }),
                encoding="utf-8",
            )
            crews2, _ = ad.poll()
            self.assertEqual(crews2[0].zone, "ready")
            self.assertEqual(crews2[0].activity, "idle")
            self.assertEqual(crews2[0].tasks_done, 1)

    def test_claude_code_v21_ai_title_and_end_turn_completion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "C--Temp-demo_repo"
            proj.mkdir(parents=True)
            sess_f = proj / "sess-v21.jsonl"
            rows = [
                {"type": "user", "cwd": "/tmp/demo_repo", "message": {"role": "user", "content": "Read app.py, add a greet function, and inspect files"}},
                {"type": "ai-title", "aiTitle": "Add greet helper to app.py"},
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "model": "claude-sonnet-4-6",
                        "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": "Done adding greet()."}],
                    },
                },
                {"type": "system", "subtype": "turn_duration", "durationMs": 4200},
            ]
            sess_f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            ad = ClaudeCodeAdapter(projects_dir=Path(td), privacy=self._make_pf("full"))
            crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].full_name, "Add greet helper to app.py")
            self.assertEqual(crews[0].zone, "ready")
            self.assertEqual(crews[0].tasks_done, 1)

    def test_claude_real_taskcreate_without_taskid_reaches_100_percent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "C--workspace-PlanApp"
            proj.mkdir(parents=True)
            sess_f = proj / "sess-plan.jsonl"
            rows = [
                {"type": "user", "cwd": "C:\\workspace\\PlanApp", "message": {"role": "user", "content": "Ship feature"}},
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [
                            {"type": "tool_use", "id": "toolu_01A", "name": "TaskCreate", "input": {"subject": "Step 1"}},
                            {"type": "tool_use", "id": "toolu_01B", "name": "TaskCreate", "input": {"subject": "Step 2"}},
                            {"type": "tool_use", "id": "toolu_01C", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}},
                            {"type": "tool_use", "id": "toolu_01D", "name": "TaskUpdate", "input": {"taskId": "2", "status": "completed"}},
                        ],
                    },
                },
            ]
            sess_f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            ad = ClaudeCodeAdapter(projects_dir=Path(td), privacy=self._make_pf("safe"))
            crews, _ = ad.poll()
            self.assertAlmostEqual(crews[0].progress_pct or 0.0, 1.0, places=2)
            self.assertEqual(crews[0].progress_done, 2)
            self.assertEqual(crews[0].progress_total, 2)

    def test_codex_max_sessions_never_evicts_captain_for_subagents(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            today = Path(td) / time.strftime("%Y") / time.strftime("%m") / time.strftime("%d")
            today.mkdir(parents=True)
            (today / "rollout-cap.jsonl").write_text(
                "\n".join(
                    json.dumps(x)
                    for x in (
                        {"type": "session_meta", "payload": {"id": "cap-main", "cwd": "/repo/App"}},
                        {"type": "event_msg", "payload": {"type": "user_message", "message": "Run audit"}},
                        {"type": "event_msg", "payload": {"type": "task_complete"}},
                    )
                ) + "\n",
                encoding="utf-8",
            )
            for idx in range(3):
                (today / f"rollout-sub-{idx}.jsonl").write_text(
                    "\n".join(
                        json.dumps(x)
                        for x in (
                            {"type": "session_meta", "payload": {"id": f"sub-{idx}", "cwd": "/repo/App", "agent_role": "explorer", "source": {"subagent": {"thread_spawn": {"parent_thread_id": "cap-main"}}}}},
                            {"type": "response_item", "payload": {"type": "function_call", "name": "grep", "call_id": f"c{idx}"}},
                        )
                    ) + "\n",
                    encoding="utf-8",
                )
            ad = CodexCliAdapter(sessions_dir=Path(td), privacy=self._make_pf("safe"), max_sessions=2)
            crews, _ = ad.poll()
            caps = [c for c in crews if not c.is_subagent]
            subs = [c for c in crews if c.is_subagent]
            self.assertEqual(len(caps), 1)
            self.assertEqual(len(subs), 3)
            self.assertTrue(all(s.parent_id == caps[0].id for s in subs))

    def test_lmstudio_partial_write_recovery_aborted_no_resurrection_and_minimal_model_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conv_f = Path(td) / "1796916689999.conversation.json"
            now_s = time.time()
            # 1) Partial/truncated write -> must NOT permanently cache (size, mtime)
            conv_f.write_text('{"name": "Broken partial', encoding="utf-8")
            ad = LMStudioChatAdapter(conversations_dir=Path(td), privacy=self._make_pf("minimal"), idle_decay_seconds=180.0)
            crews0, _ = ad.poll(now=now_s)
            self.assertEqual(crews0, [])

            # 2) Complete valid write of an aborted chat (>300s old user prompt, fresh mtime) -> MUST stay ready & strip model in minimal!
            conv_f.write_text(
                json.dumps({
                    "name": "Aborted prompt",
                    "tokenCount": 500,
                    "lastUsedModel": {"identifier": "google/gemma-4-e4b"},
                    "userLastMessagedAt": int((now_s - 400.0) * 1000),
                    "assistantLastMessagedAt": int((now_s - 500.0) * 1000),
                }),
                encoding="utf-8",
            )
            ad._last_discover = 0.0
            crews1, _ = ad.poll(now=now_s)
            self.assertEqual(len(crews1), 1)
            self.assertEqual(crews1[0].zone, "ready")
            self.assertEqual(crews1[0].model, "")

    def test_webhook_decaying_subagent_lingers_instead_of_instant_delete(self) -> None:
        wa = WebhookAdapter(privacy=self._make_pf("safe"), working_idle_decay_seconds=60.0, subagent_retire_seconds=25.0)
        wa.ingest_event({"id": "cap-1", "name": "Cap", "zone": "working", "activity": "coding"}, now=1000.0)
        wa.ingest_event({"id": "sub-1", "parent_id": "cap-1", "is_subagent": True, "name": "Sub", "zone": "working", "activity": "searching"}, now=1000.0)
        # Decay fires at 1070s -> subagent MUST transition to ready & linger (not delete in same tick!)
        crews1, _ = wa.poll(now=1070.0)
        sub1 = next((c for c in crews1 if c.id == "sub-1"), None)
        self.assertIsNotNone(sub1)
        self.assertEqual(sub1.zone, "ready")
        # After 26s more (1096s > 1070 + 25), subagent cleanly retires!
        crews2, _ = wa.poll(now=1096.0)
        self.assertFalse(any(c.id == "sub-1" for c in crews2))


if __name__ == "__main__":
    unittest.main()
