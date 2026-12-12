"""Real integration & regression tests for Batch 1 Hardening (P0-1, P0-2, P1-B1..P1-B13 + P2)."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import socket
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
from idlecrews.adapters.codex_cli import CodexCliAdapter
from idlecrews.adapters.demo import DemoAdapter
from idlecrews.adapters.lmstudio_chat import LMStudioChatAdapter
from idlecrews.adapters.local_ai import LocalAIAdapter
from idlecrews.adapters.webhook import WebhookAdapter
from idlecrews.engine import WorldEngine
from idlecrews.schema import CrewMember
from idlecrews.privacy import PrivacyFilter
from idlecrews.server import IdleCrewsServer

ROOT = Path(__file__).resolve().parents[1]


def _load_mod(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Batch1HardeningTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # P0-1: Windows Fail-Open (deleted python.exe/.venv) + Injection safety ($ / $(whoami) / Thai)
    # ------------------------------------------------------------------
    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell hook execution test")
    def test_p0_1_windows_failopen_deleted_python_and_shell_injection_safety(self) -> None:
        cur = _load_mod("examples/cursor_hook.py", "_b1_cursor_hook")
        cc = _load_mod("examples/claude_code_hook.py", "_b1_claude_hook")
        with tempfile.TemporaryDirectory() as td:
            # Directory containing $, $(whoami), and Thai characters to prove ZERO shell expansion/injection!
            tricky = Path(td) / "Dev$1 $(whoami) งานของฉัน"
            tricky.mkdir(parents=True)
            marker_file = tricky / "pwned.txt"
            missing_py = str(tricky / "deleted_venv" / "Scripts" / "python.exe")
            real_cur = ROOT / "examples" / "cursor_hook.py"
            real_cc = ROOT / "examples" / "claude_code_hook.py"

            # 1) Cursor Python fail-open wrapper when python.exe is DELETED
            cmd_shell = cur._build_failopen_command(real_cur, "beforeShellExecution", missing_py)
            cmd_prompt = cur._build_failopen_command(real_cur, "beforeSubmitPrompt", missing_py)
            cmd_after = cur._build_failopen_command(real_cur, "afterFileEdit", missing_py)
            # Also test injection string directly inside script path: $(Set-Content ...)
            inj_script = tricky / "cursor_hook.py"
            cmd_inj = cur._build_failopen_command(inj_script, "beforeShellExecution", missing_py)

            # Execute via Cursor's outer PowerShell wrapper AND via cmd.exe (shell=True)!
            for label, cmd, expected in (
                ("cursor-shell-ps", cmd_shell, {"permission": "allow"}),
                ("cursor-prompt-ps", cmd_prompt, {"continue": True}),
                ("cursor-inj-ps", cmd_inj, {"permission": "allow"}),
            ):
                r_ps = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {cmd}"],
                    input="{}",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(r_ps.returncode, 0, f"{label} PS rc!=0: {r_ps.stderr}")
                self.assertEqual(json.loads(r_ps.stdout.strip()), expected, f"{label} bad stdout: {r_ps.stdout!r}")
                self.assertNotIn("whoami", r_ps.stdout.lower())

                r_cmd = subprocess.run(cmd, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=20)
                self.assertEqual(r_cmd.returncode, 0, f"{label} cmd rc!=0: {r_cmd.stderr}")
                self.assertEqual(json.loads(r_cmd.stdout.strip()), expected, f"{label} cmd bad stdout: {r_cmd.stdout!r}")

            r_after = subprocess.run(cmd_after, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(r_after.returncode, 0, r_after.stderr)

            # 2) Cursor PS1 fail-open wrapper when .ps1 file is DELETED and path has $/$(whoami)/Thai
            missing_ps1 = tricky / "idlecrews_cursor_hook.ps1"
            cmd_ps1 = cur._build_ps1_failopen_command(missing_ps1, "beforeMCPExecution")
            r_ps1 = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {cmd_ps1}"],
                input="{}",
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(r_ps1.returncode, 0, r_ps1.stderr)
            self.assertEqual(json.loads(r_ps1.stdout.strip()), {"permission": "allow"})

            # 3) Claude Code fail-open wrapper when python.exe is DELETED and path has $/$(whoami)/Thai
            cmd_cc = cc._build_failopen_command(real_cc, missing_py)
            r_cc = subprocess.run(cmd_cc, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(r_cc.returncode, 0, r_cc.stderr)
            self.assertFalse(marker_file.exists())

    # ------------------------------------------------------------------
    # P0-2: Cursor hook offline with cli_ev == "" must NOT drain stdin before checking hook_event_name
    # ------------------------------------------------------------------
    def test_p0_2_cursor_hook_offline_no_cli_arg_emits_allow_json(self) -> None:
        script = ROOT / "examples" / "cursor_hook.py"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            closed_port = s.getsockname()[1]
        env = os.environ.copy()
        env["IDLECREWS_URL"] = f"http://127.0.0.1:{closed_port}/api/event"
        for ev_name, expected in (
            ("beforeShellExecution", {"permission": "allow"}),
            ("beforeMCPExecution", {"permission": "allow"}),
            ("subagentStart", {"permission": "allow"}),
            ("beforeSubmitPrompt", {"continue": True}),
        ):
            r = subprocess.run(
                [sys.executable, "-S", str(script)],  # NOTE: NO cli_ev arg!
                input=json.dumps({"hook_event_name": ev_name, "conversation_id": "offline-c1", "command": "ls"}),
                text=True,
                encoding="utf-8",
                capture_output=True,
                env=env,
                timeout=5,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout.strip()), expected, f"Failed for offline {ev_name}: {r.stdout!r}")

    # ------------------------------------------------------------------
    # P1-B2 + P1-B1: REAL PS1 hook -> REAL IdleCrewsServer (full 529B+ CSP headers) + Subagent never kills Captain
    # ------------------------------------------------------------------
    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell real IdleCrewsServer integration test")
    def test_p1_b1_b2_real_ps1_hook_against_real_server_csp_headers_and_subagent_safety(self) -> None:
        cur = _load_mod("examples/cursor_hook.py", "_b1_ps1_live")
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.start_background()
                port = int(srv._httpd.server_address[1])
                try:
                    # Verify real raw HTTP response (status + CSP/security headers + JSON body) exceeds old 512B buffer!
                    with socket.create_connection(("127.0.0.1", port), timeout=3.0) as raw_sock:
                        req_body = b'{"id":"probe","source":"cursor","zone":"working"}'
                        req_hdr = (
                            f"POST /api/event HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                            f"Content-Type: application/json\r\nContent-Length: {len(req_body)}\r\n"
                            f"Connection: close\r\n\r\n"
                        ).encode("ascii")
                        raw_sock.sendall(req_hdr + req_body)
                        chunks = []
                        while True:
                            part = raw_sock.recv(4096)
                            if not part:
                                break
                            chunks.append(part)
                        raw_resp = b"".join(chunks)
                    self.assertGreater(len(raw_resp), 512, f"Real server raw HTTP response must exceed old 512B buffer, got {len(raw_resp)}B")
                    self.assertIn(b'"ok": true', raw_resp.lower())

                    # Write real PS1 hook to a path with spaces, $, and Thai characters!
                    ps1_dir = Path(td) / "Hook$Dir ไทย"
                    ps1_dir.mkdir(parents=True)
                    ps1_path = ps1_dir / "idlecrews_cursor_hook.ps1"
                    ps1_path.write_text(cur._WIN_PS1_HOOK_BODY, encoding="utf-8-sig")

                    env = os.environ.copy()
                    env["IDLECREWS_URL"] = f"http://127.0.0.1:{port}/api/event"

                    def _fire_ps1(ev: str, payload: dict) -> tuple[int, str, float]:
                        cmd = cur._build_ps1_failopen_command(ps1_path, ev)
                        t0 = time.perf_counter()
                        res = subprocess.run(
                            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {cmd}"],
                            input=json.dumps(payload, ensure_ascii=False),
                            text=True,
                            encoding="utf-8",
                            capture_output=True,
                            env=env,
                            timeout=15,
                        )
                        return res.returncode, res.stdout.strip(), (time.perf_counter() - t0) * 1000.0

                    # 1) Captain starts working via real PS1 hook -> real IdleCrewsServer
                    rc, out, ms = _fire_ps1(
                        "beforeSubmitPrompt",
                        {
                            "hook_event_name": "beforeSubmitPrompt",
                            "conversation_id": "cap-parent-1",
                            "workspace_roots": ["/workspace/DemoApp"],
                            "prompt": "Refactor auth module",
                        },
                    )
                    self.assertEqual(rc, 0)
                    self.assertEqual(json.loads(out), {"continue": True})

                    # 2) Subagent #1 and #2 spawn under Captain (Cursor 3.33+ child conversation_id)
                    rc, out, _ = _fire_ps1(
                        "subagentStart",
                        {
                            "hook_event_name": "subagentStart",
                            "conversation_id": "cap-parent-1",
                            "subagent_id": "sub-alpha",
                            "subagent_type": "research",
                            "workspace_roots": ["/workspace/DemoApp"],
                        },
                    )
                    self.assertEqual(rc, 0)
                    self.assertEqual(json.loads(out), {"permission": "allow"})

                    rc, out, _ = _fire_ps1(
                        "subagentStart",
                        {
                            "hook_event_name": "subagentStart",
                            "conversation_id": "cap-parent-1",
                            "subagent_id": "sub-beta",
                            "subagent_type": "explore",
                            "workspace_roots": ["/workspace/DemoApp"],
                        },
                    )
                    self.assertEqual(rc, 0)
                    self.assertEqual(json.loads(out), {"permission": "allow"})

                    # 3) Subagent #1 finishes with child conversation_id != parent_conversation_id!
                    # P1-B1: MUST NOT kill/idle Captain OR sibling subagent #2!
                    for ev_end in ("afterAgentResponse", "stop", "sessionEnd"):
                        rc, _, _ = _fire_ps1(
                            ev_end,
                            {
                                "hook_event_name": ev_end,
                                "conversation_id": "child-conv-alpha",
                                "parent_conversation_id": "cap-parent-1",
                                "parent_agent_id": "sub-alpha",
                                "workspace_roots": ["/workspace/DemoApp"],
                            },
                        )
                        self.assertEqual(rc, 0)

                    # Verify server state: Captain is STILL working & sibling sub-beta is STILL alive!
                    snap = srv.engine.tick().to_dict()
                    by_id = {c["id"]: c for c in snap["crews"]}
                    self.assertIn("cursor-cap-parent-1", by_id, f"Captain was killed by child sessionEnd! crew={list(by_id)}")
                    self.assertIn(by_id["cursor-cap-parent-1"]["zone"], ("briefing", "working"))
                    self.assertIn("cursor-sub-sub-beta", by_id, f"Sibling subagent wiped! crew={list(by_id)}")
                    self.assertEqual(by_id["cursor-sub-sub-beta"]["zone"], "working")
                finally:
                    srv.stop()

    # ------------------------------------------------------------------
    # P1-B3: Snapshot cache generation guard (real two-thread race: full -> minimal never resurrects stale full snapshot)
    # ------------------------------------------------------------------
    def test_p1_b3_snapshot_cache_epoch_prevents_full_mode_resurrection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.engine.privacy.set_mode("full")
                srv.engine.ingest_event({
                    "id": "secret-session-42",
                    "source": "cursor",
                    "name": "TopSecretRoadmap",
                    "project": "SecretClient",
                    "tool": "Bash",
                    "model": "claude-opus-4",
                    "zone": "working",
                    "activity": "coding",
                    "detail": "Editing secret_billing.py",
                })

                # Real 2-thread race: Thread A enters _refresh_snapshot_now() under mode="full",
                # pauses mid-tick while Thread B switches privacy to "minimal" + invalidates cache!
                entered_tick = threading.Event()
                release_tick = threading.Event()
                orig_tick = srv.engine.tick
                first_call = [True]

                def _slow_first_tick(*args, **kwargs):
                    snap = orig_tick(*args, **kwargs)
                    if first_call[0]:
                        first_call[0] = False
                        entered_tick.set()
                        release_tick.wait(timeout=3.0)
                    return snap

                srv.engine.tick = _slow_first_tick  # type: ignore[method-assign]
                t_race = threading.Thread(target=srv._refresh_snapshot_now, daemon=True)
                t_race.start()
                self.assertTrue(entered_tick.wait(timeout=3.0))

                # Switch to minimal & invalidate cache BEFORE Thread A finishes writing its stale full snapshot!
                srv.engine.privacy.set_mode("minimal")
                srv._invalidate_snapshot_cache()
                release_tick.set()
                t_race.join(timeout=3.0)

                # Epoch guard MUST have rejected Thread A's stale "full" snapshot and refreshed to minimal!
                fresh_snap, fresh_json, _ = srv._get_cached_snapshot()
                d = fresh_snap.to_dict()
                self.assertEqual(d["stats"]["privacy_mode"], "minimal")
                for leaked in ("secret-session-42", "TopSecretRoadmap", "SecretClient", "claude-opus-4", "secret_billing", '"Bash"'):
                    self.assertNotIn(leaked, fresh_json, f"Stale full-mode field leaked into minimal snapshot: {leaked}")
                self.assertTrue(len(d["crews"]) >= 1)
                for c0 in d["crews"]:
                    self.assertEqual(c0["source"], "agent")
                    self.assertIn(c0["tool"], ("", "agent"))
                    self.assertEqual(c0["model"], "")

    # ------------------------------------------------------------------
    # P1-B4: Decayed webhook must NOT stamp updated_at=now or clobber fresh native Claude session
    # ------------------------------------------------------------------
    def test_p1_b4_decayed_webhook_does_not_clobber_fresh_native_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            wh = WebhookAdapter(privacy=pf, default_ttl=600.0, working_idle_decay_seconds=360.0)
            t0 = 1_700_000_000.0
            wh.ingest_event({
                "id": "claude-sess-xyz",
                "source": "claude_code",
                "name": "Fix bug",
                "project": "DemoApp",
                "zone": "working",
                "activity": "coding",
            }, now=t0)
            # At t0 + 361s, webhook decays to ready, but updated_at MUST stay at t0 (not jump to t0+361)!
            crews, _ = wh.poll(now=t0 + 361.0)
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].zone, "ready")
            self.assertLessEqual(crews[0].updated_at, t0 + 0.1)

            # Now simulate WorldEngine merging live native Claude session (t0+355s, working) with decayed webhook (t0, ready)
            native_crew = CrewMember(
                id="claude-sess-xyz",
                source="claude_code",
                name="Fix bug",
                full_name="Fix bug",
                project="DemoApp",
                zone="working",
                activity="coding",
                updated_at=t0 + 355.0,
            )
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                eng = WorldEngine(initial_mode="live")
                eng.webhook_adapter = wh
                empty = mock.Mock()
                empty.poll.return_value = ([], [])
                eng.live_adapter = empty
                eng.codex_cli_adapter = empty
                eng.lmstudio_chat_adapter = empty
                eng.local_ai_adapter = empty
                cc_stub = mock.Mock()
                cc_stub.poll.return_value = ([native_crew], [])
                eng.claude_code_adapter = cc_stub
                snap = eng.tick(now=t0 + 362.0).to_dict()
                c = next(x for x in snap["crews"] if x["id"] == "claude-sess-xyz")
                self.assertEqual(c["zone"], "working", "Decayed webhook clobbered live native working turn!")

    # ------------------------------------------------------------------
    # P1-B5: Antigravity ask_question wakes on GENERIC tool-result & never retires while waiting
    # ------------------------------------------------------------------
    def test_p1_b5_antigravity_ask_question_wakes_and_does_not_retire_while_waiting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            ad = AntigravityAdapter(privacy=pf, brain_dirs=[Path(td)])
            from idlecrews.adapters.antigravity import _SessionTrack
            tr = _SessionTrack(
                session_id="ag-test-1",
                transcript_path=Path(td) / "transcript.jsonl",
                color_index=0,
                zone="ready",
                activity="waiting",
                updated_at=1000.0,
            )
            # Simulate GENERIC tool result arriving after user answers ask_question
            ad._parse_line(
                tr,
                json.dumps({"type": "GENERIC", "content": "User selected Option A"}),
                1005.0,
                False,
                [],
            )
            self.assertEqual(tr.zone, "working")
            self.assertEqual(tr.activity, "thinking")

    # ------------------------------------------------------------------
    # P1-B6 + P1-B13: Privacy regexes (Thai/lowercase Users, file://, /root/, sanitize_model IP/port, pre-truncation, demo.py)
    # ------------------------------------------------------------------
    def test_p1_b6_b13_privacy_regexes_pre_truncation_and_demo_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            pf.set_mode("full")

            # Thai & lowercase spaced Windows usernames + file:// + /root/
            for raw, forbidden in (
                (r"Opening C:\Users\สมชาย ใจดี\secret\plan.docx", "สมชาย"),
                (r"Reading C:\Users\john smith\private\notes.txt", "john smith"),
                ("Open file:///C:/Users/alice/secret.pdf now", "alice"),
                ("Edit /root/.ssh/id_rsa for prod", "/root"),
            ):
                out = pf.sanitize_detail("reading", raw)
                self.assertNotIn(forbidden, out, f"Leaked {forbidden!r} in {out!r}")

            # sanitize_model redacts IPv4:port, host:port, phone, while preserving normal YYYYMMDD model dates!
            m_ip = pf.sanitize_model("192.168.1.50:5000/my-model")
            self.assertNotIn("192.168.1.50", m_ip)
            self.assertNotIn("5000", m_ip)
            m_host = pf.sanitize_model("gpu.internal.corp:8080/llama3")
            self.assertNotIn("gpu.internal.corp", m_host)
            m_date = pf.sanitize_model("claude-sonnet-4-20250514")
            self.assertEqual(m_date, "claude-sonnet-4-20250514")

            # Pre-truncation sensitive prompt (>64 chars before secret!) in Claude Code & Codex CLI & LM Studio Chat
            pf.set_mode("safe")
            long_secret_prompt = "A" * 80 + " my password is super-secret-xyz and SSN 123-45-6789"
            self.assertTrue(pf.is_sensitive_text(long_secret_prompt))

            # DemoAdapter must sanitize_model in minimal mode (P1-B13)
            pf.set_mode("minimal")
            demo = DemoAdapter(pf)
            demo_crews, _ = demo.poll(now=1_700_000_000.0)
            for dc in demo_crews:
                self.assertEqual(dc.model, "", f"Demo leaked model in minimal mode: {dc.model!r}")

    # ------------------------------------------------------------------
    # P1-B7 + P1-B8: Claude Code parent heartbeat from subagents + TaskCreate reset on new user turn
    # ------------------------------------------------------------------
    def test_p1_b7_b8_claude_parent_alive_during_subagent_and_taskcreate_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "projects" / "my-proj"
            sub_dir = root / "sess-parent" / "subagents"
            sub_dir.mkdir(parents=True)
            t0 = 1_700_000_000.0

            parent_jsonl = root / "sess-parent.jsonl"
            parent_lines = [
                {"type": "user", "timestamp": "2026-01-01T00:00:00Z", "cwd": "/work/DemoApp", "message": {"content": "Build feature X"}},
                {"type": "assistant", "timestamp": "2026-01-01T00:00:02Z", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "TaskCreate", "input": {"subject": "Step 1"}}]}},
                {"type": "assistant", "timestamp": "2026-01-01T00:00:05Z", "message": {"content": [{"type": "tool_use", "id": "t2", "name": "TaskUpdate", "input": {"taskId": "1", "status": "completed"}}]}},
            ]
            parent_jsonl.write_text("\n".join(json.dumps(x) for x in parent_lines) + "\n", encoding="utf-8")
            os.utime(parent_jsonl, (t0, t0))

            sub_jsonl = sub_dir / "agent-sub1.jsonl"
            sub_lines = [
                {"type": "user", "timestamp": "2026-01-01T00:05:30Z", "message": {"content": "Run research"}},
                {"type": "assistant", "timestamp": "2026-01-01T00:05:40Z", "message": {"content": [{"type": "tool_use", "id": "s1", "name": "Grep", "input": {"pattern": "foo"}}]}},
            ]
            sub_jsonl.write_text("\n".join(json.dumps(x) for x in sub_lines) + "\n", encoding="utf-8")
            # Subagent is fresh (t0 + 340s), while parent file is older than 300s idle_decay!
            os.utime(sub_jsonl, (t0 + 340.0, t0 + 340.0))

            pf = PrivacyFilter(Path(td) / "privacy.json")
            ad = ClaudeCodeAdapter(projects_dir=Path(td) / "projects", privacy=pf, lookback_seconds=1200.0, idle_decay_seconds=300.0)
            # Parse timestamps pinned cleanly by patching _parse_iso -> None so mtime governs deterministic clock
            with mock.patch("idlecrews.adapters.claude_code._parse_iso", return_value=None):
                crews, _ = ad.poll(now=t0 + 350.0)
                by_id = {c.id: c for c in crews}
                self.assertIn("claude-sess-parent", by_id)
                self.assertEqual(by_id["claude-sess-parent"].zone, "working", "Parent decayed despite active subagent!")
                self.assertEqual(by_id["claude-sess-parent"].progress_pct, 1.0)

                # Now append a NEW user turn -> P1-B8: progress_pct MUST reset to None (not stay stuck at 100%)!
                with parent_jsonl.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": "user", "cwd": "/work/DemoApp", "message": {"content": "Start turn 2"}}) + "\n")
                os.utime(parent_jsonl, (t0 + 360.0, t0 + 360.0))
                crews2, _ = ad.poll(now=t0 + 361.0)
                cap2 = next(c for c in crews2 if c.id == "claude-sess-parent")
                self.assertIsNone(cap2.progress_pct, "Stale 100% progress leaked into new user turn!")

    # ------------------------------------------------------------------
    # P1-B9: Codex CLI top-level agent_role, turn_context doesn't overwrite thread_id, no-parent subagent surfaces
    # ------------------------------------------------------------------
    def test_p1_b9_codex_agent_role_turn_context_and_orphan_subagent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sess_dir = Path(td) / "sessions"
            sess_dir.mkdir(parents=True)
            t0 = 1_700_000_000.0
            f1 = sess_dir / "rollout-sub.jsonl"
            lines = [
                {"type": "session_meta", "payload": {"id": "thr-sub-1", "thread_source": "subagent", "agent_role": "reviewer", "cwd": "/work/Repo"}},
                {"type": "turn_context", "payload": {"id": "turn-999-wrong", "model": "gpt-5-codex"}},
                {"type": "event_msg", "payload": {"type": "user_message", "message": "Review diff"}},
            ]
            f1.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            os.utime(f1, (t0, t0))

            pf = PrivacyFilter(Path(td) / "privacy.json")
            ad = CodexCliAdapter(sessions_dir=sess_dir, privacy=pf, lookback_seconds=600.0)
            with mock.patch("idlecrews.adapters.codex_cli._parse_iso", return_value=None):
                crews, _ = ad.poll(now=t0 + 5.0)
            self.assertEqual(len(crews), 1, "Subagent without parent_thread_id was silently dropped!")
            # Verify track kept original session_meta thread_id and captured top-level agent_role
            tr = next(iter(ad._tracks.values()))
            self.assertEqual(tr.thread_id, "thr-sub-1")
            self.assertEqual(tr.subagent_role, "reviewer")

    # ------------------------------------------------------------------
    # P1-B10 + P1-B11: ComfyUI history deletion monotonic guard + llama.cpp 501 / KoboldCPP 401 standby
    # ------------------------------------------------------------------
    def test_p1_b10_b11_comfy_history_deletion_and_llamacpp_kobold_standby(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            ad = LocalAIAdapter(privacy=pf)

            # P1-B10: ComfyUI history deletion (number drops from 5 -> 4) must NOT trigger fake GPU job,
            # while a real new job (number 6 > 5) DOES wake working!
            def _mock_comfy_hist(hist_payload: dict):
                def _fake_get(url: str, timeout: float = 0.28, max_bytes: int = 524288):
                    if url.endswith("/queue"):
                        return {"queue_running": [], "queue_pending": []}
                    if "/history" in url:
                        return hist_payload
                    return None
                return _fake_get

            t0 = 1_700_000_000.0
            with mock.patch("idlecrews.adapters.local_ai._http_get_json", side_effect=_mock_comfy_hist({
                "job-5": {"prompt": [5, "job-5", {}, {}]},
            })):
                ad._probe_worker_thread({8188}, now=t0)
                ad._last_check_at = t0
                crews1, _ = ad.poll(now=t0 + 0.5)
                self.assertEqual(crews1[0].zone, "ready")  # cold prime = standby
                self.assertEqual(ad._comfy_last_history_num, 5)

            # User deletes job-5 from ComfyUI history -> highest remaining is job-4 (4 < 5)!
            with mock.patch("idlecrews.adapters.local_ai._http_get_json", side_effect=_mock_comfy_hist({
                "job-4": {"prompt": [4, "job-4", {}, {}]},
            })):
                ad._probe_worker_thread({8188}, now=t0 + 5.0)
                ad._last_check_at = t0 + 5.0
                crews2, _ = ad.poll(now=t0 + 5.5)
                self.assertEqual(crews2[0].zone, "ready", "Deleting ComfyUI history falsely triggered working!")

            # Real new fast job-6 (6 > 5) MUST wake ComfyUI working!
            with mock.patch("idlecrews.adapters.local_ai._http_get_json", side_effect=_mock_comfy_hist({
                "job-6": {"prompt": [6, "job-6", {}, {}]},
            })):
                ad._probe_worker_thread({8188}, now=t0 + 10.0)
                ad._last_check_at = t0 + 10.0
                crews3, _ = ad.poll(now=t0 + 10.5)
                self.assertEqual(crews3[0].zone, "working", "New ComfyUI history job-6 failed to wake working!")
                self.assertEqual(ad._comfy_last_history_num, 6)

            # P1-B11: llama.cpp without --slots (/slots -> None) AND KoboldCPP auth (/extra/perf -> None) stay standby!
            ad2 = LocalAIAdapter(privacy=pf)
            def _fake_llama_kobold(url: str, timeout: float = 0.28, max_bytes: int = 524288):
                if ":8080/props" in url:
                    return {"default_generation_settings": {}, "model_path": "/models/gemma-27b.gguf"}
                if ":8080/slots" in url:
                    return None  # HTTP 501 Not Implemented when --slots omitted!
                if ":5001/api/v1/model" in url:
                    return {"result": "gemma-27b"}
                if ":5001/api/extra/generate/check" in url:
                    return None  # HTTP 401/403 password-protected!
                return None

            with mock.patch("idlecrews.adapters.local_ai._http_get_json", side_effect=_fake_llama_kobold):
                ad2._probe_worker_thread({8080, 5001}, now=t0 + 10.0)
                ad2._last_check_at = t0 + 10.0
                crews_lk, _ = ad2.poll(now=t0 + 10.5)
            by_proj = {c.project: c for c in crews_lk}
            self.assertIn("llama.cpp", by_proj)
            self.assertEqual(by_proj["llama.cpp"].zone, "ready", "llama.cpp without --slots got stuck working!")
            self.assertIn("KoboldCPP", by_proj)
            self.assertEqual(by_proj["KoboldCPP"].zone, "ready", "KoboldCPP with 401 got stuck working!")

    # ------------------------------------------------------------------
    # Round 1 Red-Team Regression Tests (P0-1 broken venv stub, sync_titles $, N-client SSE, Webhook poll, Minimal IDs)
    # ------------------------------------------------------------------
    @unittest.skipUnless(sys.platform == "win32", "Windows broken-venv stub test")
    def test_r1_p0_broken_venv_python_stub_emits_allow_json(self) -> None:
        cur = _load_mod("examples/cursor_hook.py", "_r1_broken_venv")
        with tempfile.TemporaryDirectory() as td:
            tricky = Path(td) / "Dev$1 งาน"
            tricky.mkdir(parents=True)
            # Broken venv stub: file EXISTS (Test-Path == True) but exits 103 with empty stdout!
            broken_py = tricky / "broken_python.cmd"
            broken_py.write_text("@exit /b 103\r\n", encoding="ascii")
            broken_ps1 = tricky / "broken_hook.ps1"
            broken_ps1.write_text("exit 103\r\n", encoding="ascii")
            real_cur = ROOT / "examples" / "cursor_hook.py"

            for label, cmd, expected in (
                ("py-shell", cur._build_failopen_command(real_cur, "beforeShellExecution", str(broken_py)), {"permission": "allow"}),
                ("py-prompt", cur._build_failopen_command(real_cur, "beforeSubmitPrompt", str(broken_py)), {"continue": True}),
                ("ps1-mcp", cur._build_ps1_failopen_command(broken_ps1, "beforeMCPExecution"), {"permission": "allow"}),
            ):
                self.assertNotIn("$", cmd, f"{label} command leaked literal $ inside outer quotes: {cmd}")
                r = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {cmd}"],
                    input="{}",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(r.returncode, 0, f"{label} rc={r.returncode} err={r.stderr}")
                self.assertEqual(json.loads(r.stdout.strip()), expected, f"{label} bad stdout={r.stdout!r}")

    @unittest.skipUnless(sys.platform == "win32", "Windows sync_titles outer PowerShell test")
    def test_r1_p1_sync_titles_zero_dollar_survives_outer_powershell(self) -> None:
        import idlecrews.sync_titles as st_mod

        with tempfile.TemporaryDirectory() as td:
            tricky = Path(td) / "Dev$1 ไทย"
            tricky.mkdir(parents=True)
            broken_py = tricky / "broken_py.cmd"
            broken_py.write_text("@exit /b 103\r\n", encoding="ascii")
            hooks_json = Path(td) / "hooks.json"
            ok = st_mod.set_antigravity_hook(True, python_exe=str(broken_py), hooks_path=str(hooks_json))
            self.assertTrue(ok)
            cmd = json.loads(hooks_json.read_text(encoding="utf-8"))["idlecrews-title-sync"]["SessionStart"][0]["command"]
            self.assertNotIn("$", cmd, f"sync_titles command leaked literal $: {cmd}")
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"& {cmd}"],
                input="{}",
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout.strip()), {})

    def test_r1_p1_server_n_client_snapshot_coalescing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="demo")
                tick_calls = 0
                orig_tick = srv.engine.tick
                barrier = threading.Barrier(6)

                def _slow_tick(*a, **kw):
                    nonlocal tick_calls
                    tick_calls += 1
                    time.sleep(0.08)
                    return orig_tick(*a, **kw)

                srv.engine.tick = _slow_tick  # type: ignore[method-assign]
                srv._invalidate_snapshot_cache()
                results = []

                def _worker():
                    barrier.wait()
                    results.append(srv._get_cached_snapshot())

                threads = [threading.Thread(target=_worker) for _ in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=5.0)
                self.assertEqual(len(results), 6)
                self.assertEqual(tick_calls, 1, f"Expected 1 coalesced tick for 6 concurrent readers, got {tick_calls}!")

    def test_r1_p1_webhook_captain_decay_retires_children_no_keyerror_no_ghosts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            wh = WebhookAdapter(privacy=pf, default_ttl=600.0, working_idle_decay_seconds=100.0, subagent_retire_seconds=10.0)
            t0 = 1_700_000_000.0
            wh.ingest_event({"id": "cap-1", "source": "cursor", "zone": "working", "activity": "coding"}, now=t0)
            wh.ingest_event({"id": "sub-1", "parent_id": "cap-1", "is_subagent": True, "source": "cursor", "zone": "ready", "activity": "idle"}, now=t0)
            wh.ingest_event({"id": "sub-2", "parent_id": "cap-1", "is_subagent": True, "source": "cursor", "zone": "working", "activity": "reading"}, now=t0)
            # Also test reversed insertion order (subagent before captain) to exercise Pass 2 ghost prevention!
            wh.ingest_event({"id": "sub-before", "parent_id": "cap-2", "is_subagent": True, "source": "cursor", "zone": "working", "activity": "reading"}, now=t0)
            wh.ingest_event({"id": "cap-2", "source": "cursor", "zone": "working", "activity": "coding"}, now=t0)

            # At t0+120s: already-ready sub-1 (>10s old) retires immediately; working subs decay to ready & linger;
            # then at t0+131s (>10s after decay) ALL lingering subagents retire cleanly with 0 KeyError & 0 ghosts!
            crews1, _ = wh.poll(now=t0 + 120.0)
            by_id1 = {c.id: c for c in crews1}
            self.assertNotIn("sub-1", by_id1, "Expired ready subagent should retire immediately!")
            self.assertEqual(by_id1["sub-2"].zone, "ready")
            self.assertEqual(by_id1["sub-before"].zone, "ready")

            crews2, _ = wh.poll(now=t0 + 131.0)
            ids2 = {c.id for c in crews2}
            self.assertEqual(ids2, {"cap-1", "cap-2"}, f"Ghost subagents survived linger retirement: {ids2}")

    def test_r1_p1_minimal_mode_anonymizes_unmapped_ids_and_source(self) -> None:
        from idlecrews.schema import CommPulse

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                eng = WorldEngine(initial_mode="live")
                eng.set_privacy_mode("minimal")
                empty = mock.Mock()
                empty.poll.return_value = ([], [])
                eng.live_adapter = empty
                eng.claude_code_adapter = empty
                eng.codex_cli_adapter = empty
                eng.lmstudio_chat_adapter = empty
                eng.local_ai_adapter = empty

                crew = CrewMember(
                    id="cursor-raw-session-uuid",
                    source="cursor",
                    tool="cursor",
                    name="Secret",
                    full_name="Secret",
                    project="SecretProj",
                    zone="working",
                    activity="communicating",
                    is_subagent=True,
                    parent_id="cursor-unmapped-parent-uuid",
                    consulting_peer_id="ag-unmapped-peer-1",
                    answering_peer_id="ag-unmapped-peer-2",
                )
                pulse = CommPulse(
                    id="p-1",
                    from_id="cursor-raw-session-uuid",
                    to_id="ag-unmapped-peer-9",
                    kind="message",
                    label="secret-peer-name",
                    created_at=time.time(),
                    ttl=10.0,
                )
                wh_stub = mock.Mock()
                wh_stub.poll.return_value = ([crew], [pulse])
                eng.webhook_adapter = wh_stub

                snap = eng.tick().to_dict()
                blob = json.dumps(snap)
                for raw_leak in (
                    "cursor-raw-session-uuid",
                    "cursor-unmapped-parent-uuid",
                    "ag-unmapped-peer-1",
                    "ag-unmapped-peer-2",
                    "ag-unmapped-peer-9",
                    '"cursor"',
                ):
                    self.assertNotIn(raw_leak, blob, f"Raw identifier/vendor leaked in minimal mode: {raw_leak}")
                self.assertEqual(snap["stats"]["source"], "agent")
                self.assertTrue(len(eng._minimal_id_rev) >= 1)

                # Leaving minimal mode MUST clear _minimal_id_rev!
                eng.set_privacy_mode("safe")
                eng.tick()
                self.assertEqual(eng._minimal_id_rev, {})

    def test_r2_p1_cursor_sessionend_subagent_never_kills_captain_and_child_cid_stop(self) -> None:
        """Round 2 P1-1 + P2-2: subagent sessionEnd without parent_conversation_id must NOT also_remove Captain,
        and subagentStop with child_conversation_id must NOT wipe unrelated sibling subagents."""
        cur = _load_mod("examples/cursor_hook.py", "_r2_cursor_se")
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                srv = IdleCrewsServer(ui_dir=ROOT / "ui", host="127.0.0.1", port=0, initial_mode="live")
                srv.start_background()
                port = int(srv._httpd.server_address[1])
                try:
                    env = os.environ.copy()
                    env["IDLECREWS_URL"] = f"http://127.0.0.1:{port}/api/event"
                    script = ROOT / "examples" / "cursor_hook.py"

                    def _py_hook(ev: str, payload: dict) -> None:
                        r = subprocess.run(
                            [sys.executable, "-S", str(script), ev],
                            input=json.dumps(payload),
                            text=True,
                            encoding="utf-8",
                            capture_output=True,
                            env=env,
                            timeout=10,
                        )
                        self.assertEqual(r.returncode, 0, r.stderr)

                    # Seed Captain + 2 subagents
                    _py_hook("beforeSubmitPrompt", {"hook_event_name": "beforeSubmitPrompt", "conversation_id": "cap-r2", "workspace_roots": ["/workspace/App"]})
                    _py_hook("subagentStart", {"hook_event_name": "subagentStart", "conversation_id": "cap-r2", "subagent_id": "sub-one", "subagent_type": "research"})
                    _py_hook("subagentStart", {"hook_event_name": "subagentStart", "conversation_id": "cap-r2", "subagent_id": "sub-two", "subagent_type": "browser"})

                    # 1) Subagent sessionEnd WITHOUT parent_conversation_id -> MUST remove ONLY sub-one, keeping Captain & sub-two!
                    _py_hook("sessionEnd", {"hook_event_name": "sessionEnd", "conversation_id": "cap-r2", "subagent_id": "sub-one"})
                    ids1 = {c.id for c in srv.engine.tick().crews}
                    self.assertIn("cursor-cap-r2", ids1, "Subagent sessionEnd without parent_conversation_id killed Captain!")
                    self.assertNotIn("cursor-sub-sub-one", ids1)
                    self.assertIn("cursor-sub-sub-two", ids1)

                    # 2) subagentStop with child_conversation_id ONLY (no subagent_id) -> MUST NOT wipe sibling sub-two!
                    _py_hook("subagentStart", {"hook_event_name": "subagentStart", "conversation_id": "cap-r2", "subagent_id": "child-conv-3"})
                    _py_hook("subagentStop", {"hook_event_name": "subagentStop", "conversation_id": "cap-r2", "child_conversation_id": "child-conv-3"})
                    ids2 = {c.id for c in srv.engine.tick().crews}
                    self.assertIn("cursor-cap-r2", ids2)
                    self.assertIn("cursor-sub-sub-two", ids2, "subagentStop with child_conversation_id wiped sibling subagent!")
                    self.assertNotIn("cursor-sub-child-conv-3", ids2)

                    # 3) Captain sessionEnd WITH agent_id -> MUST remove Captain AND retire its children (sub-two)!
                    _py_hook("sessionEnd", {"hook_event_name": "sessionEnd", "conversation_id": "cap-r2", "agent_id": "ag-captain-9"})
                    ids3 = {c.id for c in srv.engine.tick().crews}
                    self.assertNotIn("cursor-cap-r2", ids3)
                    self.assertNotIn("cursor-sub-sub-two", ids3, "Captain sessionEnd with agent_id orphaned child subagent!")
                finally:
                    srv.stop()

    def test_r2_p2_webhook_active_subagent_heartbeat_and_minimal_pulse_id_and_lowercase_users(self) -> None:
        from idlecrews.schema import CommPulse

        with tempfile.TemporaryDirectory() as td:
            pf = PrivacyFilter(Path(td) / "privacy.json")
            # 1) Lowercase c:\users\john smith without trailing slash redacted completely!
            pf.set_mode("full")
            san_u = pf.sanitize_detail("reading", r"Opening c:\users\john smith")
            self.assertNotIn("john", san_u.lower())
            self.assertNotIn("smith", san_u.lower())

            # 2) Active subagent heartbeat keeps parent Cursor captain alive past 90s!
            wh = WebhookAdapter(privacy=pf, default_ttl=600.0, working_idle_decay_seconds=300.0, subagent_retire_seconds=25.0)
            t0 = 1_700_000_000.0
            wh.ingest_event({"id": "cursor-c1", "source": "cursor", "zone": "working", "activity": "thinking"}, now=t0)
            wh.ingest_event({"id": "cursor-sub-1", "parent_id": "cursor-c1", "is_subagent": True, "source": "cursor", "zone": "working", "activity": "coding"}, now=t0 + 85.0)
            crews, _ = wh.poll(now=t0 + 100.0)
            by_id = {c.id: c for c in crews}
            self.assertEqual(by_id["cursor-c1"].zone, "working", "Captain decayed at 90s despite active subagent heartbeat!")
            self.assertEqual(by_id["cursor-sub-1"].zone, "working")

            # 3) Minimal mode strips vendor prefix from CommPulse.id (no 'agy-p-' / 'wh-p-' leak)!
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                eng = WorldEngine(initial_mode="live")
                eng.set_privacy_mode("minimal")
                empty = mock.Mock()
                empty.poll.return_value = ([], [])
                eng.live_adapter = empty
                eng.claude_code_adapter = empty
                eng.codex_cli_adapter = empty
                eng.lmstudio_chat_adapter = empty
                eng.local_ai_adapter = empty
                wh_s = mock.Mock()
                wh_s.poll.return_value = (
                    [],
                    [CommPulse(id="agy-p-42", from_id="a1", to_id="ARCHIVE", kind="ask_archive", label="Past Log", created_at=time.time(), ttl=10.0)],
                )
                eng.webhook_adapter = wh_s
                snap = eng.tick().to_dict()
                self.assertTrue(len(snap["pulses"]) == 1)
                self.assertFalse(snap["pulses"][0]["id"].startswith("agy-"), f"Pulse ID leaked vendor prefix: {snap['pulses'][0]['id']}")
                self.assertTrue(snap["pulses"][0]["id"].startswith("p-"))

    def test_run_workflow_subagents_without_parent_id_and_finish_tool_retire(self) -> None:
        """Antigravity run_workflow workers have agent_name!='' with empty parent_conversation_id & end via `finish`."""
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            app_root = Path(td) / "antigravity"
            brain = app_root / "brain"
            brain.mkdir(parents=True)
            db_path = app_root / "conversation_summaries.db"
            t_now = time.time()

            cap_wf = "11111111-1111-4111-8111-111111111111"
            cap_idle = "22222222-2222-4222-8222-222222222222"
            sub_live = "33333333-3333-4333-8333-333333333333"
            sub_just_done = "44444444-4444-4444-8444-444444444444"
            sub_old_done = "55555555-5555-4555-8555-555555555555"
            sub_orphan = "66666666-6666-4666-8666-666666666666"

            def _write_tr(cid: str, events: list[dict], mtime: float) -> None:
                p = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
                os.utime(p, (mtime, mtime))

            iso = lambda ts: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))

            _write_tr(cap_wf, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 60), "content": "Run parallel audit"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 50), "tool_calls": [{"name": "run_workflow", "args": {"Description": "Audit batch"}}]},
            ], t_now - 10)
            _write_tr(cap_idle, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 120), "content": "Old task"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 110), "content": "All done!"},
            ], t_now - 110)
            _write_tr(sub_live, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 20), "content": "Analyze chunk 1"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 5), "tool_calls": [{"name": "read_file", "args": {"Path": "/workspace/a.txt"}}]},
            ], t_now - 5)
            _write_tr(sub_just_done, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 20), "content": "Analyze chunk 2"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 6), "tool_calls": [{"name": "finish", "args": {"result": "ok"}}]},
                {"step_index": 2, "type": "GENERIC", "created_at": iso(t_now - 5), "content": "Created At: 2026-01-01T00:00:00Z\nCompleted At: 2026-01-01T00:00:01Z\nTask is complete. Summarize what you did and do not call any more tools."},
            ], t_now - 5)
            _write_tr(sub_old_done, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 60), "content": "Analyze chunk 3"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 46), "tool_calls": [{"name": "finish", "args": {"result": "ok"}}]},
                {"step_index": 2, "type": "GENERIC", "created_at": iso(t_now - 45), "content": "Created At: 2026-01-01T00:00:00Z\nCompleted At: 2026-01-01T00:00:01Z\nTask is complete. Summarize what you did and do not call any more tools."},
            ], t_now - 45)
            _write_tr(sub_orphan, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 10), "content": "Orphan workflow worker"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 4), "tool_calls": [{"name": "read_file", "args": {"Path": "/workspace/b.txt"}}]},
            ], t_now - 4)

            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, project_id TEXT, "
                "workspace_uris TEXT, parent_conversation_id TEXT, agent_name TEXT)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (cap_wf, "Workflow Boss", "Workflow Boss", "proj-wf-1", "", "", ""),
                    (cap_idle, "Idle Neighbor", "Idle Neighbor", "proj-wf-1", "", "", ""),
                    (sub_live, "", "Analyze chunk 1", "proj-wf-1", "", "", "research"),
                    (sub_just_done, "", "Analyze chunk 2", "proj-wf-1", "", "", "research"),
                    (sub_old_done, "", "Analyze chunk 3", "proj-wf-1", "", "", "research"),
                    (sub_orphan, "", "Orphan workflow worker", "proj-unmatched", "", "", "research"),
                ],
            )
            conn.commit()
            conn.close()

            pf = PrivacyFilter(Path(td) / "privacy.json")
            pf.set_mode("full")
            ad = AntigravityAdapter(privacy=pf, brain_dirs=[brain], subagent_retire_seconds=25.0)
            crews, _ = ad.poll(now=t_now)
            by_id = {c.id: c for c in crews}

            # 1) Live workflow worker MUST attach to cap_wf (NOT cap_idle, NOT misclassified as Captain!)
            self.assertIn(sub_live, by_id)
            self.assertTrue(by_id[sub_live].is_subagent)
            self.assertEqual(by_id[sub_live].parent_id, cap_wf)
            self.assertEqual(by_id[sub_live].role, "research")
            self.assertEqual(by_id[sub_live].zone, "working")

            # 2) Just-finished workflow worker (`finish` + `Task is complete.`) MUST be ready & idle (NOT stuck `Using finish`!)
            self.assertIn(sub_just_done, by_id)
            self.assertTrue(by_id[sub_just_done].is_subagent)
            self.assertEqual(by_id[sub_just_done].parent_id, cap_wf)
            self.assertEqual(by_id[sub_just_done].zone, "ready")
            self.assertEqual(by_id[sub_just_done].activity, "idle")
            self.assertNotIn("Using finish", by_id[sub_just_done].detail)

            # 3) Old finished workflow worker (45s > 25s retire) MUST be retired completely!
            self.assertNotIn(sub_old_done, by_id, "Finished run_workflow subagent lingered past retire window!")

            # 4) Unmatched-project workflow worker MUST still be is_subagent=True (never promoted to Captain!)
            self.assertIn(sub_orphan, by_id)
            self.assertTrue(by_id[sub_orphan].is_subagent)
            self.assertEqual(by_id[sub_orphan].role, "research")

    def test_run_workflow_edge_cases_captain_finish_rewake_ranking_and_titled_worker(self) -> None:
        """Verify all Red-Team edge cases: Captain `finish` not hijacked, re-woken subagent stays working,
        active `run_workflow` captain beats older workflow captain, and titled workflow worker stays subagent."""
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            app_root = Path(td) / "antigravity"
            brain = app_root / "brain"
            brain.mkdir(parents=True)
            db_path = app_root / "conversation_summaries.db"
            t_now = time.time()
            iso = lambda ts: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))

            cap_old_wf = "aaaa1111-1111-4111-8111-111111111111"
            cap_new_wf = "bbbb2222-2222-4222-8222-222222222222"
            cap_mcp_fin = "cccc3333-3333-4333-8333-333333333333"
            sub_titled = "dddd4444-4444-4444-8444-444444444444"
            sub_rewoken = "eeee5555-5555-4555-8555-555555555555"

            def _write_tr(cid: str, events: list[dict], mtime: float) -> None:
                p = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
                os.utime(p, (mtime, mtime))

            # Captain A ran run_workflow 5 min ago, now actively editing files (newer updated_at!)
            _write_tr(cap_old_wf, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 310), "content": "Old wf"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 300), "tool_calls": [{"name": "run_workflow", "args": {"Description": "Old"}}]},
                {"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 2), "tool_calls": [{"name": "edit_file", "args": {"Path": "/workspace/x.py"}}]},
            ], t_now - 2)
            # Captain B just launched run_workflow 15s ago (currently waiting -> older updated_at than Captain A!)
            _write_tr(cap_new_wf, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 20), "content": "New wf"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 15), "tool_calls": [{"name": "run_workflow", "args": {"Description": "New"}}]},
            ], t_now - 15)
            # Captain C calls a custom MCP tool named `finish` -> MUST stay working (NEVER hijacked as subagent!)
            _write_tr(cap_mcp_fin, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 10), "content": "Deploy"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 3), "tool_calls": [{"name": "finish", "args": {"release": "rc1"}}]},
            ], t_now - 3)
            # Titled workflow worker in same project -> MUST stay subagent and attach to cap_new_wf (NOT cap_old_wf!)
            _write_tr(sub_titled, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 12), "content": "Check slice"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 4), "tool_calls": [{"name": "read_file", "args": {"Path": "/workspace/s.py"}}]},
            ], t_now - 4)
            # Subagent called `finish` and then got re-woken by SYSTEM_MESSAGE -> MUST stay working!
            _write_tr(sub_rewoken, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": iso(t_now - 25), "content": "First pass"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": iso(t_now - 10), "tool_calls": [{"name": "finish", "args": {"result": "pass1"}}]},
                {"step_index": 2, "type": "SYSTEM_MESSAGE", "created_at": iso(t_now - 2), "content": f"[Message] sender={cap_new_wf} content=Do one more check"},
            ], t_now - 2)

            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, project_id TEXT, "
                "workspace_uris TEXT, parent_conversation_id TEXT, agent_name TEXT)"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (cap_old_wf, "Old WF Boss", "Old WF Boss", "proj-shared", "", "", ""),
                    (cap_new_wf, "New WF Boss", "New WF Boss", "proj-shared", "", "", ""),
                    (cap_mcp_fin, "Deploy Captain", "Deploy Captain", "proj-other", "", "", ""),
                    (sub_titled, "Custom Worker Title", "Check slice", "proj-shared", "", "", "research"),
                    (sub_rewoken, "", "First pass", "proj-shared", "", cap_new_wf, "research"),
                ],
            )
            conn.commit()
            conn.close()

            pf = PrivacyFilter(Path(td) / "privacy.json")
            pf.set_mode("full")
            ad = AntigravityAdapter(privacy=pf, brain_dirs=[brain], subagent_retire_seconds=25.0)
            crews, _ = ad.poll(now=t_now)
            by_id = {c.id: c for c in crews}

            self.assertEqual(by_id[cap_mcp_fin].zone, "working", "Captain calling custom `finish` tool was hijacked to ready!")
            self.assertFalse(by_id[cap_mcp_fin].is_subagent)
            self.assertTrue(by_id[sub_titled].is_subagent, "Titled workflow worker was promoted to Captain!")
            self.assertEqual(by_id[sub_titled].parent_id, cap_new_wf, "Older workflow captain stole active workflow worker!")
            self.assertEqual(by_id[sub_rewoken].zone, "working", "Re-woken subagent was immediately re-killed by stale finish tool!")


if __name__ == "__main__":
    unittest.main()
