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
            r_broken = subprocess.run(broken_cmd, shell=True, input="{}", text=True, capture_output=True, timeout=10)
            self.assertEqual(r_broken.returncode, 0, f"Fail-open violated: {r_broken.stderr}")

            # Uninstall cleanly removes only IdleCrews entries and keeps user hook
            r_un = subprocess.run(
                [sys.executable, str(script), "--uninstall", "--settings", str(settings_path)],
                capture_output=True,
                text=True,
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
            r_bcur = subprocess.run(broken_cur, shell=True, input="{}", text=True, capture_output=True, timeout=10)
            self.assertEqual(r_bcur.returncode, 0, r_bcur.stderr)
            self.assertEqual(json.loads(r_bcur.stdout.strip()), {"permission": "allow"})

            r_un = subprocess.run(
                [sys.executable, str(script), "--uninstall", "--hooks-file", str(hooks_path)],
                capture_output=True,
                text=True,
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
                    r = subprocess.run(cmd_run, shell=True, input="{}", text=True, capture_output=True, timeout=10)
                    self.assertEqual(r.returncode, 0, f"Claude POSIX fail-open failed: {r.stderr}")

                for ev_arg, expected in (
                    ("beforeShellExecution", {"permission": "allow"}),
                    ("beforeSubmitPrompt", {"continue": True}),
                ):
                    for cmd_run in (
                        cur._build_failopen_command(real_cur, ev_arg, missing_py),
                        cur._build_failopen_command(missing_sc, ev_arg, sys.executable),
                    ):
                        r = subprocess.run(cmd_run, shell=True, input="{}", text=True, capture_output=True, timeout=10)
                        self.assertEqual(r.returncode, 0, f"Cursor POSIX fail-open failed: {r.stderr}")
                        self.assertEqual(json.loads(r.stdout.strip()), expected)

                r_after = subprocess.run(
                    cur._build_failopen_command(real_cur, "afterFileEdit", missing_py),
                    shell=True,
                    input="{}",
                    text=True,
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
            ):
                cmd_live = cur._build_failopen_command(cur_script, ev_arg, sys.executable)
                self.assertNotIn('\\"', cmd_live)
                cmd_broken = cur._build_failopen_command(deleted_cur, ev_arg, sys.executable)
                for c_run in (cmd_live, cmd_broken):
                    r = subprocess.run(
                        [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", f"& {c_run}"],
                        input="{}",
                        text=True,
                        capture_output=True,
                        timeout=10,
                    )
                    self.assertEqual(r.returncode, 0, f"PS5.1 failed for {ev_arg}: {r.stderr}")
                    self.assertEqual(r.stderr.strip(), "", f"PS5.1 stderr for {ev_arg}: {r.stderr}")
                    self.assertEqual(json.loads(r.stdout.strip()), expected)

            cc_broken = cc._build_failopen_command(deleted_cc, sys.executable)
            r_cc = subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", f"& {cc_broken}"],
                input="{}",
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(r_cc.returncode, 0, r_cc.stderr)
            self.assertEqual(r_cc.stderr.strip(), "")


if __name__ == "__main__":
    unittest.main()
