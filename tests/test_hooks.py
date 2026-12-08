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


if __name__ == "__main__":
    unittest.main()
