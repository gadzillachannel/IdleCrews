# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for real Antigravity projectId grouping & sync_titles project cache."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import idlecrews.sync_titles as sync_titles_mod
from idlecrews.adapters.antigravity import AntigravityAdapter
from idlecrews.privacy import PrivacyFilter


class AntigravityProjectsTests(unittest.TestCase):
    def _write_transcript(self, brain: Path, cid: str, lines: list[dict]) -> None:
        t = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    def test_outside_of_project_never_merges_into_mentioned_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            # Conversation A: real project IdleCrews
            cid_a = "11111111-1111-1111-1111-111111111111"
            self._write_transcript(brain, cid_a, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Work on D:\\Projects\\IdleCrews\\src\\app.py</USER_REQUEST>"},
            ])
            # Conversation B: same project UUID as A, even without touching any path yet -> inherits IdleCrews!
            cid_b = "22222222-2222-2222-2222-222222222222"
            self._write_transcript(brain, cid_b, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Check status</USER_REQUEST>"},
            ])
            # Conversation C: outside-of-project chat that mentions D:\Projects\Agent and D:\Projects\Lylfu
            cid_c = "33333333-3333-3333-3333-333333333333"
            self._write_transcript(brain, cid_c, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Check D:\\Projects\\Agent\\scripts\\x.py and D:\\Projects\\Lylfu\\README.md</USER_REQUEST>"},
            ])

            (cfg / "session_titles_cache.json").write_text(json.dumps({
                cid_a: "IdleCrews Dev",
                cid_b: "IdleCrews Docs",
                cid_c: "English Tutor",
            }), encoding="utf-8")
            (cfg / "session_projects_cache.json").write_text(json.dumps({
                cid_a: "proj-uuid-idlecrews",
                cid_b: "proj-uuid-idlecrews",
                cid_c: "outside-of-project",
            }), encoding="utf-8")

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("safe")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain)
                crews, _ = ad.poll()

            by_id = {c.id: c for c in crews}
            self.assertEqual(by_id[cid_a].project, "IdleCrews")
            self.assertEqual(by_id[cid_b].project, "IdleCrews")
            self.assertEqual(by_id[cid_c].project, "")
            self.assertEqual(by_id[cid_c].name, "English Tutor")

    def test_shared_chrome_profile_ignored_and_votes_not_frozen_at_8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            cid = "44444444-4444-4444-4444-444444444444"
            lines = [
                # Shared Chrome profile paths under Projects\Agent MUST be ignored
                {"type": "GENERIC", "created_at": now_iso, "content": r"Using D:\Projects\Agent\chrome_mcp_profile and D:\Projects\Agent\chrome_quotelab_profile"},
                # Even 4 early mentions of OldRepo shouldn't freeze out 10 mentions of RealRepo
                {"type": "GENERIC", "created_at": now_iso, "content": " ".join([r"D:\Projects\OldRepo\a.py"] * 4)},
                {"type": "GENERIC", "created_at": now_iso, "content": " ".join([r"D:\Projects\RealRepo\b.py"] * 10)},
            ]
            self._write_transcript(brain, cid, lines)
            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("safe")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain)
                crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].project, "RealRepo")

    def test_sync_titles_persists_both_titles_and_project_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config"
            logs = Path(td) / "logs"
            cfg.mkdir()
            logs.mkdir()
            fake_payload = json.dumps({
                "conversations": [
                    {
                        "id": "conv-1",
                        "annotations": {"title": "Personal Secretary"},
                        "metadata": {"projectId": "outside-of-project"},
                        "state": {"summary": "Personal Secretary"},
                    },
                    {
                        "id": "conv-2",
                        "annotations": {"title": "IdleCrews Dev"},
                        "metadata": {"projectId": "uuid-ic"},
                        "state": {"summary": "IdleCrews Dev"},
                    },
                ]
            }).encode("utf-8")

            with mock.patch.dict("os.environ", {"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:53001", "ANTIGRAVITY_CSRF_TOKEN": "tok"}), \
                 mock.patch.object(sync_titles_mod, "_http_post_json", return_value=fake_payload):
                n = sync_titles_mod.sync_titles(
                    throttle_sec=0.0,
                    cache_path=str(cfg / "session_titles_cache.json"),
                    stamp_path=str(logs / ".stamp"),
                )
            self.assertEqual(n, 2)
            titles = json.loads((cfg / "session_titles_cache.json").read_text(encoding="utf-8"))
            projects = json.loads((cfg / "session_projects_cache.json").read_text(encoding="utf-8"))
            self.assertEqual(titles["conv-1"], "Personal Secretary")
            self.assertEqual(projects["conv-1"], "outside-of-project")
            self.assertEqual(projects["conv-2"], "uuid-ic")

    def test_chunked_complete_parser_ignores_header_zero_and_handles_extensions(self) -> None:
        # Packet 1: headers end with "max-age=0\r\n\r\n" and ZERO body yet -> MUST be False!
        hdr = bytearray(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nCache-Control: max-age=0\r\n\r\n")
        body_start = len(hdr)
        self.assertFalse(sync_titles_mod._is_chunked_complete(hdr, body_start))
        # Partial chunk containing "0\r\n\r\n" inside payload -> MUST be False!
        hdr.extend(b"a\r\n123450\r\n\r\n")
        self.assertFalse(sync_titles_mod._is_chunked_complete(hdr, body_start))
        # Proper final chunk with extension + trailer -> True!
        full = bytearray(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0;ext=1\r\nX-Tr: ok\r\n\r\n")
        self.assertTrue(sync_titles_mod._is_chunked_complete(full, full.find(b"\r\n\r\n") + 4))

    def test_tail_delimiter_prevents_shared_profile_bleed_into_real_project(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            cid = "55555555-5555-5555-5555-555555555555"
            self._write_transcript(brain, cid, [
                {
                    "type": "GENERIC",
                    "created_at": now_iso,
                    "content": r"Read D:\Projects\IdleCrews\src\app.py and D:\Projects\Agent\chrome_mcp_profile",
                }
            ])
            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("safe")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain)
                crews, _ = ad.poll()
            self.assertEqual(len(crews), 1)
            self.assertEqual(crews[0].project, "IdleCrews")


if __name__ == "__main__":
    unittest.main()
