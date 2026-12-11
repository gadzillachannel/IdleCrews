"""Unit tests for fail-open Claude Code & Cursor hook installers and fast closed-port exit."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class HookScriptsTests(unittest.TestCase):
    def test_claude_hook_install_uninstall_and_fail_open(self) -> None:
        script = ROOT / "examples" / "claude_code_hook.py"
        with tempfile.TemporaryDirectory() as td:
            settings_path = Path(td) / "settings.json"
            # Pre-seed an unrelated user hook so we verify non-destructive merge
            settings_path.write_text(
                json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}]}}),
                encoding="utf-8",
            )
            r_in = subprocess.run(
                [sys.executable, str(script), "--install", "--settings", str(settings_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(r_in.returncode, 0, r_in.stderr)
            cfg = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertIn("PreToolUse", cfg["hooks"])
            self.assertIn("SessionEnd", cfg["hooks"])
            self.assertIn("SubagentStart", cfg["hooks"])
            # User's own hook MUST still be preserved
            pre_cmds = [h["command"] for grp in cfg["hooks"]["PreToolUse"] for h in grp.get("hooks", [])]
            self.assertIn("echo hi", pre_cmds)
            ic_cmds = [c for c in pre_cmds if "claude_code_hook.py" in c]
            self.assertEqual(len(ic_cmds), 1)
            # Fail-open wrapper check: replace forward-slash normalized path so script is ACTUALLY missing!
            norm_script = str(script.resolve()).replace("\\", "/")
            self.assertIn(norm_script, ic_cmds[0])
            broken_cmd = ic_cmds[0].replace(norm_script, str(Path(td) / "deleted_hook.py").replace("\\", "/"))
            r_broken = subprocess.run(broken_cmd, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(r_broken.returncode, 0, f"Fail-open violated: {r_broken.stderr}")

            # Uninstall cleanly removes only IdleCrews entries and keeps user hook
            r_un = subprocess.run(
                [sys.executable, str(script), "--uninstall", "--settings", str(settings_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(r_un.returncode, 0, r_un.stderr)
            cfg2 = json.loads(settings_path.read_text(encoding="utf-8"))
            pre_cmds2 = [h["command"] for grp in cfg2["hooks"]["PreToolUse"] for h in grp.get("hooks", [])]
            self.assertEqual(pre_cmds2, ["echo hi"])

    def test_cursor_hook_install_uninstall_and_closed_port_fast_exit(self) -> None:
        script = ROOT / "examples" / "cursor_hook.py"
        with tempfile.TemporaryDirectory() as td:
            hooks_path = Path(td) / "hooks.json"
            r_in = subprocess.run(
                [sys.executable, str(script), "--install", "--hooks-file", str(hooks_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(r_in.returncode, 0, r_in.stderr)
            cfg = json.loads(hooks_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg.get("version"), 1)
            self.assertIn("beforeSubmitPrompt", cfg["hooks"])

            # Closed-port fast exit benchmark + mandatory Cursor before* allow JSON stdout!
            # Allocate a guaranteed-unused ephemeral port dynamically so host services never collide!
            import os, socket
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as _s:
                _s.bind(("127.0.0.1", 0))
                closed_port = _s.getsockname()[1]
            full_env = os.environ.copy()
            full_env["IDLECREWS_URL"] = f"http://127.0.0.1:{closed_port}/api/event"
            t0 = time.perf_counter()
            r_run = subprocess.run(
                [sys.executable, "-S", str(script), "beforeSubmitPrompt"],
                input=json.dumps({"hook_event_name": "beforeSubmitPrompt", "conversation_id": "c1", "prompt": "hi"}),
                text=True,
                encoding="utf-8",
                capture_output=True,
                env=full_env,
                timeout=5,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(r_run.returncode, 0)
            self.assertEqual(json.loads(r_run.stdout.strip()), {"continue": True})
            self.assertLess(elapsed_ms, 1500.0, f"Hook took too long on closed port: {elapsed_ms:.1f} ms")

            # Also verify deleted-folder fail-open wrapper emits {"permission": "allow"} for beforeShellExecution!
            shell_cmd = cfg["hooks"]["beforeShellExecution"][0]["command"]
            norm_cur = str(script.resolve()).replace("\\", "/")
            self.assertIn(norm_cur, shell_cmd)
            broken_cur = shell_cmd.replace(norm_cur, str(Path(td) / "deleted_cursor_hook.py").replace("\\", "/"))
            r_bcur = subprocess.run(broken_cur, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(r_bcur.returncode, 0, r_bcur.stderr)
            self.assertEqual(json.loads(r_bcur.stdout.strip()), {"permission": "allow"})

            r_un = subprocess.run(
                [sys.executable, str(script), "--uninstall", "--hooks-file", str(hooks_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(r_un.returncode, 0, r_un.stderr)
            cfg2 = json.loads(hooks_path.read_text(encoding="utf-8"))
            self.assertEqual(cfg2["hooks"], {})

    def test_posix_fail_open_shell_wrapper_survives_missing_python_and_script(self) -> None:
        import importlib.util
        from unittest import mock

        def _load(rel: str, name: str):
            spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        cc = _load("examples/claude_code_hook.py", "_test_cc_posix")
        cur = _load("examples/cursor_hook.py", "_test_cur_posix")
        fake_py = "/opt/homebrew/Cellar/python@3.12/3.12.99/bin/python3"
        fake_sc_cc = Path("/tmp/Idle Crews/claude_code_hook.py")
        fake_sc_cur = Path("/tmp/Idle Crews/cursor_hook.py")

        with mock.patch.object(cc.sys, "platform", "darwin"), mock.patch.object(cur.sys, "platform", "darwin"):
            cmd_cc = cc._build_failopen_command(fake_sc_cc, fake_py)
            cmd_shell = cur._build_failopen_command(fake_sc_cur, "beforeShellExecution", fake_py)
            cmd_prompt = cur._build_failopen_command(fake_sc_cur, "beforeSubmitPrompt", fake_py)
            cmd_after = cur._build_failopen_command(fake_sc_cur, "afterFileEdit", fake_py)

        # POSIX wrapper must guard script existence, preserve HOOK_MARKER, and fail open on missing python binary too
        self.assertIn("claude_code_hook.py", cmd_cc)
        self.assertTrue(cmd_cc.startswith("[ -f ") and cmd_cc.endswith("|| true"))
        self.assertIn("cursor_hook.py", cmd_shell)
        self.assertIn('|| printf \'%s\\n\' \'{"permission": "allow"}\'', cmd_shell)
        self.assertIn('|| printf \'%s\\n\' \'{"continue": true}\'', cmd_prompt)
        self.assertTrue(cmd_after.endswith("|| true"))

        # On POSIX runners (macOS / Linux CI), execute both missing-script AND missing-python cases in real /bin/sh!
        if sys.platform != "win32":
            with tempfile.TemporaryDirectory() as td:
                real_cc = ROOT / "examples" / "claude_code_hook.py"
                real_cur = ROOT / "examples" / "cursor_hook.py"
                missing_py = str(Path(td) / "upgraded_away_python3")
                missing_sc = Path(td) / "deleted_cursor_hook.py"

                for cmd_run in (
                    cc._build_failopen_command(real_cc, missing_py),
                    cc._build_failopen_command(missing_sc, sys.executable),
                ):
                    r = subprocess.run(cmd_run, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=10)
                    self.assertEqual(r.returncode, 0, f"Claude POSIX fail-open failed: {r.stderr}")

                for ev_arg, expected in (
                    ("beforeShellExecution", {"permission": "allow"}),
                    ("beforeSubmitPrompt", {"continue": True}),
                ):
                    for cmd_run in (
                        cur._build_failopen_command(real_cur, ev_arg, missing_py),
                        cur._build_failopen_command(missing_sc, ev_arg, sys.executable),
                    ):
                        r = subprocess.run(cmd_run, shell=True, input="{}", text=True, encoding="utf-8", capture_output=True, timeout=10)
                        self.assertEqual(r.returncode, 0, f"Cursor POSIX fail-open failed: {r.stderr}")
                        self.assertEqual(json.loads(r.stdout.strip()), expected)

                r_after = subprocess.run(
                    cur._build_failopen_command(real_cur, "afterFileEdit", missing_py),
                    shell=True,
                    input="{}",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(r_after.returncode, 0, r_after.stderr)

    def test_windows_powershell_cursor_and_claude_hooks_zero_quote_breakage(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows PowerShell hook execution test")
        import importlib.util
        import shutil

        ps = shutil.which("powershell.exe") or shutil.which("powershell")
        if not ps:
            self.skipTest("powershell.exe not found")

        def _load(rel: str, name: str):
            spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        cur = _load("examples/cursor_hook.py", "_test_cur_ps")
        cc = _load("examples/claude_code_hook.py", "_test_cc_ps")
        cur_script = ROOT / "examples" / "cursor_hook.py"
        cc_script = ROOT / "examples" / "claude_code_hook.py"

        with tempfile.TemporaryDirectory() as td:
            deleted_cur = Path(td) / "deleted_cursor_hook.py"
            deleted_cc = Path(td) / "deleted_claude_hook.py"
            for ev_arg, expected in (
                ("beforeSubmitPrompt", {"continue": True}),
                ("beforeShellExecution", {"permission": "allow"}),
                ("subagentStart", {"permission": "allow"}),
            ):
                cmd_live = cur._build_failopen_command(cur_script, ev_arg, sys.executable)
                self.assertNotIn('\\"', cmd_live)
                cmd_broken = cur._build_failopen_command(deleted_cur, ev_arg, sys.executable)
                for c_run in (cmd_live, cmd_broken):
                    r = subprocess.run(
                        [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", f"& {c_run}"],
                        input="{}",
                        text=True,
                        encoding="utf-8",
                        capture_output=True,
                        timeout=20,
                    )
                    self.assertEqual(r.returncode, 0, f"PS5.1 failed for {ev_arg}: {r.stderr}")
                    self.assertEqual(r.stderr.strip(), "", f"PS5.1 stderr for {ev_arg}: {r.stderr}")
                    self.assertEqual(json.loads(r.stdout.strip()), expected)

            # Verify zero-Python PowerShell fallback (cursor_hook.ps1) works live + fail-open when deleted!
            live_ps1 = Path(td) / "cursor_hook.ps1"
            live_ps1.write_text(cur._WIN_PS1_HOOK_BODY, encoding="utf-8")
            deleted_ps1 = Path(td) / "deleted_cursor_hook.ps1"
            for ev_arg, expected in (
                ("beforeSubmitPrompt", {"continue": True}),
                ("beforeShellExecution", {"permission": "allow"}),
                ("subagentStart", {"permission": "allow"}),
            ):
                for sc_p in (live_ps1, deleted_ps1):
                    ps_cmd = cur._build_ps1_failopen_command(sc_p, ev_arg)
                    r_ps = subprocess.run(
                        [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
                        input="\ufeff{}",
                        text=True,
                        encoding="utf-8",
                        capture_output=True,
                        timeout=20,
                    )
                    self.assertEqual(r_ps.returncode, 0, f"Zero-Python PS1 failed for {ev_arg} ({sc_p.name}): {r_ps.stderr}")
                    self.assertEqual(r_ps.stderr.strip(), "", f"Zero-Python PS1 stderr: {r_ps.stderr}")
                    self.assertEqual(json.loads(r_ps.stdout.strip()), expected)

            cc_broken = cc._build_failopen_command(deleted_cc, sys.executable)
            r_cc = subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", f"& {cc_broken}"],
                input="{}",
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=20,
            )
            self.assertEqual(r_cc.returncode, 0, r_cc.stderr)
            self.assertEqual(r_cc.stderr.strip(), "")

    def test_claude_hook_strips_agent_prefix_and_handles_utf8_bom(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("_test_cc_norm", str(ROOT / "examples" / "claude_code_hook.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        posted: list[dict] = []

        def fake_post(_host, _port, _path, body: bytes, timeout: float = 0.25) -> bool:
            posted.append(json.loads(body.decode("utf-8")))
            return True

        bom_stdin = ("\ufeff" + json.dumps({
            "session_id": "sess-xyz",
            "hook_event_name": "SubagentStart",
            "agent_id": "agent-sub12345",
            "agent_type": "Explore",
            "cwd": "/tmp/MyApp",
        })).encode("utf-8")

        import io
        from unittest import mock

        class _FakeStdin:
            def __init__(self, data: bytes) -> None:
                self.buffer = io.BytesIO(data)
            def isatty(self) -> bool:
                return False

        with mock.patch.object(mod, "_fast_post_json", side_effect=fake_post), \
             mock.patch.object(mod, "_win32_listening_ports", return_value={47821}), \
             mock.patch.object(sys, "stdin", _FakeStdin(bom_stdin)):
            rc = mod.main(["SubagentStart"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]["id"], "claude-sub-sub12345")
        self.assertEqual(posted[0]["parent_id"], "claude-sess-xyz")

    def test_cursor_v333_subagent_child_conversation_never_spawns_duplicate_captain(self) -> None:
        """Regression from live Cursor 3.33.38 (Grok Build) log: subagent tool calls use child conversation_id + parent_tool_call_id + parent_agent_id."""
        import importlib.util
        import io
        from unittest import mock

        sys.path.insert(0, str(ROOT / "src"))
        from idlecrews.adapters.webhook import WebhookAdapter

        spec = importlib.util.spec_from_file_location("_test_cur_sub333", str(ROOT / "examples" / "cursor_hook.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        wa = WebhookAdapter()

        class _FakeStdin:
            def __init__(self, obj: dict) -> None:
                self.buffer = io.BytesIO(json.dumps(obj).encode("utf-8"))
            def isatty(self) -> bool:
                return False

        def fire(ev_arg: str, obj: dict) -> None:
            def _post(_h, _p, _path, body: bytes, timeout: float = 0.25) -> bool:
                wa.ingest_event(json.loads(body.decode("utf-8")))
                return True
            with mock.patch.object(mod, "_fast_post_json", side_effect=_post), \
                 mock.patch.object(mod, "_win32_listening_ports", return_value={47821}), \
                 mock.patch.object(sys, "stdin", _FakeStdin(obj)):
                rc = mod.main([ev_arg])
            self.assertEqual(rc, 0)

        call_id = "call-6e10761c-424a-4272-a494-bf6b8e8cd48b-48\nfc_686706ec-1caa-474b-8ee0-38308e1313dd_0"
        parent_conv = "0690205d-01d5-4563-b7c9-69457143e7da"
        child_conv = "ff78377f-ac02-4576-a41b-20de6551f3bf"

        # 1) Parent submits prompt
        fire("beforeSubmitPrompt", {
            "conversation_id": parent_conv, "parent_agent_id": parent_conv,
            "hook_event_name": "beforeSubmitPrompt", "model": "grok-4.7-medium",
            "workspace_roots": ["/C:/workspace/DemoRepo"],
        })
        # 2) Cursor fires subagentStart (with literal newline inside subagent_id!)
        fire("subagentStart", {
            "conversation_id": parent_conv, "parent_conversation_id": parent_conv, "parent_agent_id": parent_conv,
            "subagent_id": call_id, "tool_call_id": call_id, "subagent_type": "general-purpose",
            "model": "grok-4.7-medium", "hook_event_name": "subagentStart",
            "workspace_roots": ["/C:/workspace/DemoRepo"],
        })
        # 3) Subagent edits a file & runs a shell command (child conversation_id + parent_tool_call_id + parent_agent_id)
        fire("afterFileEdit", {
            "conversation_id": child_conv, "parent_tool_call_id": call_id, "parent_agent_id": parent_conv,
            "model": "grok-4.7-medium", "hook_event_name": "afterFileEdit",
            "workspace_roots": ["/C:/workspace/DemoRepo"],
        })
        fire("beforeShellExecution", {
            "conversation_id": child_conv, "parent_tool_call_id": call_id, "parent_agent_id": parent_conv,
            "model": "grok-4.7-medium", "hook_event_name": "beforeShellExecution",
            "workspace_roots": ["/C:/workspace/DemoRepo"],
        })
        crews_mid, _ = wa.poll()
        caps = [c for c in crews_mid if not c.is_subagent]
        subs = [c for c in crews_mid if c.is_subagent]
        self.assertEqual(len(caps), 1, f"Duplicate captain spawned: {[c.id for c in caps]}")
        self.assertEqual(caps[0].id, f"cursor-{parent_conv}")
        self.assertEqual(len(subs), 1, f"Expected 1 subagent, got {[c.id for c in subs]}")
        self.assertEqual(subs[0].parent_id, caps[0].id)
        self.assertEqual(subs[0].activity, "terminal")

        # 4) subagentStop removes subagent cleanly (and any child_conversation_id)
        fire("subagentStop", {
            "conversation_id": parent_conv, "parent_conversation_id": parent_conv, "parent_agent_id": parent_conv,
            "subagent_id": call_id, "child_conversation_id": child_conv, "subagent_type": "general-purpose",
            "hook_event_name": "subagentStop", "workspace_roots": ["/C:/workspace/DemoRepo"],
        })
        crews_after, _ = wa.poll()
        self.assertEqual([c.id for c in crews_after], [f"cursor-{parent_conv}"])

    def test_cursor_captain_shell_tool_call_id_never_spawns_phantom_subagent(self) -> None:
        """Normal captain beforeShellExecution with tool_call_id must update the captain, NOT spawn a fake subagent."""
        import importlib.util
        import io
        from unittest import mock
        import idlecrews.adapters.webhook as wh_mod
        import idlecrews.privacy as priv_mod

        spec = importlib.util.spec_from_file_location("_test_cur_nosub", str(ROOT / "examples" / "cursor_hook.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        wa = wh_mod.WebhookAdapter(privacy=priv_mod.PrivacyFilter(config_path=Path(tempfile.mkdtemp()) / "p.json"))
        posted: list[dict] = []

        def fake_post(host, port, path, body, timeout=0.25):
            payload = json.loads(body.decode("utf-8"))
            posted.append(payload)
            wa.ingest_event(payload)
            return True

        ev = {
            "conversation_id": "conv-normal-1",
            "hook_event_name": "beforeShellExecution",
            "tool_call_id": "call-abc123456",
            "command": "pytest",
            "workspace_roots": ["/C:/workspace/MyApp"],
        }
        stdin_bytes = json.dumps(ev).encode("utf-8")
        buf = io.BytesIO(stdin_bytes)
        fake_stdin = type("FakeStdin", (), {"buffer": buf, "read": lambda self, n=-1: stdin_bytes.decode("utf-8")})()
        with (
            mock.patch.object(mod, "_win32_listening_ports", return_value={47821}),
            mock.patch.object(mod, "_fast_post_json", side_effect=fake_post),
            mock.patch.object(sys, "stdin", fake_stdin),
            mock.patch.object(sys, "stdout", io.StringIO()),
        ):
            rc = mod.main(["beforeShellExecution"])
        self.assertEqual(rc, 0)
        crews, _ = wa.poll()
        self.assertEqual(len(crews), 1)
        self.assertFalse(crews[0].is_subagent)
        self.assertEqual(crews[0].id, "cursor-conv-normal-1")
        self.assertEqual(crews[0].activity, "terminal")

        # afterAgentResponse MUST return captain cleanly to ready (not resurrect to thinking/working!)
        ev_done = {
            "conversation_id": "conv-normal-1",
            "hook_event_name": "afterAgentResponse",
            "workspace_roots": ["/C:/workspace/MyApp"],
        }
        stdin_done = json.dumps(ev_done).encode("utf-8")
        fake_stdin2 = type("FakeStdin", (), {"buffer": io.BytesIO(stdin_done), "read": lambda self, n=-1: stdin_done.decode("utf-8")})()
        with (
            mock.patch.object(mod, "_win32_listening_ports", return_value={47821}),
            mock.patch.object(mod, "_fast_post_json", side_effect=fake_post),
            mock.patch.object(sys, "stdin", fake_stdin2),
            mock.patch.object(sys, "stdout", io.StringIO()),
        ):
            rc2 = mod.main(["afterAgentResponse"])
        self.assertEqual(rc2, 0)
        crews2, _ = wa.poll()
        self.assertEqual(crews2[0].zone, "ready")
        self.assertEqual(crews2[0].activity, "idle")

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell UTF-8 stdin test")
    def test_cursor_ps1_hook_preserves_utf8_thai_workspace_and_dollar_path(self) -> None:
        import http.server
        import importlib.util
        import os
        import threading

        spec = importlib.util.spec_from_file_location("_test_cur_ps1utf8", str(ROOT / "examples" / "cursor_hook.py"))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        received: list[dict] = []

        class _CapHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                ln = int(self.headers.get("Content-Length", "0") or 0)
                received.append(json.loads(self.rfile.read(ln).decode("utf-8")))
                b = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *args):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CapHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory(prefix="ic_ps1_utf8_") as td:
                ps1_dir = Path(td) / "Dev$1"
                ps1_dir.mkdir(parents=True)
                ps1 = ps1_dir / "cursor_hook.ps1"
                ps1.write_text(mod._WIN_PS1_HOOK_BODY, encoding="utf-8-sig")
                cmd = mod._build_ps1_failopen_command(ps1, "beforeSubmitPrompt")
                payload = json.dumps({
                    "hook_event_name": "beforeSubmitPrompt",
                    "conversation_id": "utf8-conv-1",
                    "workspace_roots": ["C:\\workspace\\งานของฉัน"],
                }, ensure_ascii=False).encode("utf-8")
                env = dict(os.environ)
                env["IDLECREWS_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/api/event"
                r = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                    input=payload,
                    capture_output=True,
                    env=env,
                    timeout=10.0,
                )
                self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", errors="replace"))
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0]["project"], "งานของฉัน")
                self.assertIn("งานของฉัน", received[0]["name"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
