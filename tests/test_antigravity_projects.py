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
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Work on C:\\workspace\\IdleCrews\\src\\app.py</USER_REQUEST>"},
            ])
            # Conversation B: same project UUID as A, even without touching any path yet -> inherits IdleCrews!
            cid_b = "22222222-2222-2222-2222-222222222222"
            self._write_transcript(brain, cid_b, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Check status</USER_REQUEST>"},
            ])
            # Conversation C: outside-of-project chat that mentions C:\workspace\AppAlpha and C:\workspace\AppBeta
            cid_c = "33333333-3333-3333-3333-333333333333"
            self._write_transcript(brain, cid_c, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Check C:\\workspace\\AppAlpha\\scripts\\x.py and C:\\workspace\\AppBeta\\README.md</USER_REQUEST>"},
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
                # Shared Chrome profile paths under workspace\AppAlpha MUST be ignored
                {"type": "GENERIC", "created_at": now_iso, "content": r"Using C:\workspace\AppAlpha\chrome_shared_profile and C:\workspace\AppAlpha\chrome_automation_profile"},
                # Even 4 early mentions of OldRepo shouldn't freeze out 10 mentions of RealRepo
                {"type": "GENERIC", "created_at": now_iso, "content": " ".join([r"C:\workspace\OldRepo\a.py"] * 4)},
                {"type": "GENERIC", "created_at": now_iso, "content": " ".join([r"C:\workspace\RealRepo\b.py"] * 10)},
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
                    "content": r"Read C:\workspace\IdleCrews\src\app.py and C:\workspace\AppAlpha\chrome_shared_profile",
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

    def test_projects_config_json_overrides_transcript_path_votes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            proj_cfg = root / "gemini_projects"
            cfg.mkdir(parents=True)
            proj_cfg.mkdir(parents=True)
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            cid_alpha = "a1a1a1a1-a1a1-a1a1-a1a1-a1a1a1a1a1a1"
            cid_uri = "66666666-6666-6666-6666-666666666666"
            cid_outside = "77777777-7777-7777-7777-777777777777"
            pid_alpha = "b2b2b2b2-b2b2-b2b2-b2b2-b2b2b2b2b2b2"
            pid_uri = "88888888-8888-8888-8888-888888888888"

            # AppAlpha session reads 15 files from another repo (IdleCrews) — MUST stay on "AppAlpha" island!
            self._write_transcript(brain, cid_alpha, [
                {
                    "type": "GENERIC",
                    "created_at": now_iso,
                    "content": " ".join([r"C:\workspace\IdleCrews\src\idlecrews\app.py"] * 15),
                }
            ])
            # Project JSON without "name" falls back to basename of folderUri
            self._write_transcript(brain, cid_uri, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Check</USER_REQUEST>"}
            ])
            # outside-of-project.json MUST remain standalone ("") even when file exists with name "Outside of Project"
            self._write_transcript(brain, cid_outside, [
                {"type": "USER_INPUT", "created_at": now_iso, "content": "<USER_REQUEST>Chat</USER_REQUEST>"}
            ])

            (proj_cfg / f"{pid_alpha}.json").write_text(json.dumps({
                "id": pid_alpha,
                "name": "AppAlpha",
                "projectResources": {"resources": [{"folderUri": "file:///c%3A/workspace/AppAlpha"}]},
            }), encoding="utf-8")
            (proj_cfg / f"{pid_uri}.json").write_text(json.dumps({
                "id": pid_uri,
                "name": "",
                "projectResources": {"resources": [{"folderUri": "file:///c%3A/workspace/My%20Workspace"}]},
            }), encoding="utf-8")
            (proj_cfg / "outside-of-project.json").write_text(json.dumps({
                "id": "outside-of-project",
                "name": "Outside of Project",
            }), encoding="utf-8")

            (cfg / "session_projects_cache.json").write_text(json.dumps({
                cid_alpha: pid_alpha,
                cid_uri: pid_uri,
                cid_outside: "outside-of-project",
            }), encoding="utf-8")

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("safe")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain, projects_config_dir=proj_cfg)
                crews, _ = ad.poll()
                # Path-traversal project IDs must return empty string safely
                self.assertEqual(ad._resolve_project_config_name("../outside-of-project"), "")

            by_id = {c.id: c for c in crews}
            self.assertEqual(by_id[cid_alpha].project, "AppAlpha")
            self.assertEqual(by_id[cid_uri].project, "My Workspace")
            self.assertEqual(by_id[cid_outside].project, "")

    def test_parallel_read_file_emits_cross_read_pulses_without_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            t0 = 1796200000.0
            iso0 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0))
            iso1 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + 5))
            iso2 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + 10))

            cid_a = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            cid_live = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
            cid_off = "cccccccc-cccc-cccc-cccc-cccccccccccc"

            pa = brain / cid_a / ".system_generated" / "logs" / "transcript.jsonl"
            pb = brain / cid_live / ".system_generated" / "logs" / "transcript.jsonl"
            self._write_transcript(brain, cid_a, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>Init</USER_REQUEST>"},
                {"type": "PLANNER_RESPONSE", "created_at": iso0, "content": "Ready"},
            ])
            self._write_transcript(brain, cid_live, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>Live peer</USER_REQUEST>"},
                {"type": "PLANNER_RESPONSE", "created_at": iso0, "content": "Ready"},
            ])
            import os
            os.utime(pa, (t0, t0))
            os.utime(pb, (t0, t0))

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain, projects_config_dir=root / "none")
                ad.poll(now=t0 + 1.0)

                # Turn 1: read_file on live peer + duplicate full transcript + trailing run_command (primary != read_file!)
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": iso1,
                        "content": "",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": f"C:\\Users\\Dev\\.gemini\\antigravity\\brain\\{cid_live}\\.system_generated\\logs\\transcript.jsonl"}},
                            {"name": "read_file", "args": {"Path": f"C:\\Users\\Dev\\.gemini\\antigravity\\brain\\{cid_live}\\.system_generated\\logs\\transcript_full.jsonl"}},
                            {"name": "read_file", "args": {"Path": f"C:\\Users\\Dev\\.gemini\\antigravity\\brain\\{cid_off}\\.system_generated\\logs\\transcript.jsonl"}},
                            {"name": "run_command", "args": {"CommandLine": "git status", "toolSummary": "Check git"}},
                        ],
                    }) + "\n")
                os.utime(pa, (t0 + 5.0, t0 + 5.0))
                _, pulses = ad.poll(now=t0 + 5.5)

                live_pulses = [p for p in pulses if p.kind == "ask_live" and p.from_id == cid_a and p.to_id == cid_live]
                arch_pulses = [p for p in pulses if p.kind == "ask_archive" and p.from_id == cid_a and p.to_id == "ARCHIVE"]
                self.assertEqual(len(live_pulses), 1, f"Expected 1 deduplicated ask_live pulse, got {pulses}")
                self.assertEqual(len(arch_pulses), 1, f"Expected 1 ask_archive pulse, got {pulses}")

                # Turn 2: single cross-read + update_focus (primary IS the cross-read) -> still emits ONLY 1 pulse (no double append!)
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": iso2,
                        "content": "",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": f"C:\\Users\\Dev\\.gemini\\antigravity\\brain\\{cid_live}\\.system_generated\\logs\\transcript.jsonl"}},
                            {"name": "update_focus", "args": {"focus": "Reading peer"}},
                        ],
                    }) + "\n")
                os.utime(pa, (t0 + 10.0, t0 + 10.0))
                crews2, pulses2 = ad.poll(now=t0 + 10.5)
                live_pulses2 = [p for p in pulses2 if p.kind == "ask_live" and p.from_id == cid_a and p.to_id == cid_live]
                self.assertEqual(len(live_pulses2), 1, f"Must not double-emit when primary is cross-read: {pulses2}")
                self.assertEqual({c.id: c for c in crews2}[cid_a].activity, "communicating")

    def test_rejected_send_message_cancels_fake_huddle_same_tick_and_cross_tick(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = root / "brain"
            cfg = root / "config"
            cfg.mkdir(parents=True)
            t0 = 1796201000.0

            def _iso(ts: float) -> str:
                return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))

            cid_a = "11111111-2222-3333-4444-555555555555"
            cid_b = "66666666-7777-8888-9999-aaaaaaaaaaaa"
            cid_c = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"
            pa = brain / cid_a / ".system_generated" / "logs" / "transcript.jsonl"
            pb = brain / cid_b / ".system_generated" / "logs" / "transcript.jsonl"
            pc = brain / cid_c / ".system_generated" / "logs" / "transcript.jsonl"

            for cid, p in ((cid_a, pa), (cid_b, pb), (cid_c, pc)):
                self._write_transcript(brain, cid, [
                    {"type": "USER_INPUT", "created_at": _iso(t0), "content": "<USER_REQUEST>Init</USER_REQUEST>"},
                    {"type": "PLANNER_RESPONSE", "created_at": _iso(t0), "content": "Done"},
                ])
                os.utime(p, (t0, t0))

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain, projects_config_dir=root / "none")
                ad.poll(now=t0 + 1.0)

                # Case 1: Same-poll rejected send_message -> ZERO fake huddle, ZERO ping, target stays ready!
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso(t0 + 5),
                        "content": "",
                        "tool_calls": [{"name": "send_message", "args": {"Recipient": cid_b, "Message": "Cross-project hi"}}],
                    }) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": 'cross-project messaging is not allowed: sender project "p1" does not match recipient project "p2"',
                        "created_at": _iso(t0 + 5),
                        "content": 'Created At: 2026-12-08T12:21:06+07:00\nEncountered error in step execution: cross-project messaging is not allowed',
                    }) + "\n")
                os.utime(pa, (t0 + 5.0, t0 + 5.0))
                crews, pulses = ad.poll(now=t0 + 5.5)
                by_id = {c.id: c for c in crews}
                self.assertIsNone(by_id[cid_a].consulting_peer_id)
                self.assertEqual(by_id[cid_b].zone, "ready")
                self.assertIsNone(by_id[cid_b].answering_peer_id)
                self.assertFalse(any(p.kind == "ping" for p in pulses), f"Rejected send must not emit ping: {pulses}")

                # Follow-up text reply from A explaining error -> A returns cleanly to ready (NOT stuck waiting!)
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": _iso(t0 + 6), "content": "Cannot message across projects"}) + "\n")
                os.utime(pa, (t0 + 6.0, t0 + 6.0))
                crews, _ = ad.poll(now=t0 + 6.5)
                self.assertEqual({c.id: c for c in crews}[cid_a].zone, "ready")

                # Case 2: Cross-tick rejected send_message (Tick 1 wakes B speculatively, Tick 2 sees GENERIC ERROR -> rolls back BOTH!)
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso(t0 + 15),
                        "content": "",
                        "tool_calls": [{"name": "send_message", "args": {"Recipient": cid_b, "Message": "Try again"}}],
                    }) + "\n")
                os.utime(pa, (t0 + 15.0, t0 + 15.0))
                crews_t1, _ = ad.poll(now=t0 + 15.2)
                self.assertEqual({c.id: c for c in crews_t1}[cid_a].consulting_peer_id, cid_b)
                self.assertEqual({c.id: c for c in crews_t1}[cid_b].zone, "working")

                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": "cross-project messaging is not allowed",
                        "created_at": _iso(t0 + 16),
                        "content": "Encountered error in step execution: cross-project messaging is not allowed",
                    }) + "\n")
                os.utime(pa, (t0 + 16.0, t0 + 16.0))
                crews_t2, _ = ad.poll(now=t0 + 16.2)
                by_t2 = {c.id: c for c in crews_t2}
                self.assertIsNone(by_t2[cid_a].consulting_peer_id)
                self.assertEqual(by_t2[cid_b].zone, "ready")
                self.assertEqual(by_t2[cid_b].activity, "idle")
                self.assertIsNone(by_t2[cid_b].answering_peer_id)

                # Case 3: Parallel broadcast [update_focus, send_message(B ok), send_message(C err)] -> ONLY C rolled back, B stays active!
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso(t0 + 25),
                        "content": "",
                        "tool_calls": [
                            {"name": "update_focus", "args": {"focus": "Broadcasting"}},
                            {"name": "send_message", "args": {"Recipient": cid_b, "Message": "Same project"}},
                            {"name": "send_message", "args": {"Recipient": cid_c, "Message": "Other project"}},
                        ],
                    }) + "\n")
                    fh.write(json.dumps({"type": "GENERIC", "status": "DONE", "created_at": _iso(t0 + 25), "content": "OK"}) + "\n")
                    fh.write(json.dumps({"type": "GENERIC", "status": "DONE", "created_at": _iso(t0 + 25), "content": f'Message sent to "{cid_b}".'}) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": "cross-project messaging is not allowed",
                        "created_at": _iso(t0 + 25),
                        "content": "Encountered error in step execution: cross-project messaging is not allowed",
                    }) + "\n")
                os.utime(pa, (t0 + 25.0, t0 + 25.0))
                crews_t3, pulses_t3 = ad.poll(now=t0 + 25.5)
                by_t3 = {c.id: c for c in crews_t3}
                self.assertEqual(by_t3[cid_b].zone, "working")
                self.assertEqual(by_t3[cid_b].answering_peer_id, cid_a)
                self.assertEqual(by_t3[cid_c].zone, "ready")
                self.assertIsNone(by_t3[cid_c].answering_peer_id)
                self.assertTrue(any(p.kind == "ping" and p.to_id == cid_b for p in pulses_t3))
                self.assertFalse(any(p.kind == "ping" and p.to_id == cid_c for p in pulses_t3))

                # Case 4: Out-of-order parallel [run_command, send_message(C err)] where send_message error arrives FIRST
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso(t0 + 35),
                        "content": "",
                        "tool_calls": [
                            {"name": "run_command", "args": {"CommandLine": "echo hi", "toolSummary": "Echo"}},
                            {"name": "send_message", "args": {"Recipient": cid_c, "Message": "Blocked"}},
                        ],
                    }) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": "cross-project messaging is not allowed",
                        "created_at": _iso(t0 + 35),
                        "content": "Encountered error in step execution: cross-project messaging is not allowed",
                    }) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "DONE",
                        "created_at": _iso(t0 + 36),
                        "content": "Command exited with code 0.\n\nCommand output:\nhi",
                    }) + "\n")
                os.utime(pa, (t0 + 36.0, t0 + 36.0))
                crews_t4, pulses_t4 = ad.poll(now=t0 + 36.5)
                by_t4 = {c.id: c for c in crews_t4}
                self.assertEqual(by_t4[cid_c].zone, "ready")
                self.assertIsNone(by_t4[cid_c].answering_peer_id)
                self.assertFalse(any(p.kind == "ping" and p.to_id == cid_c for p in pulses_t4))

                # Case 5: Parallel [read_file(missing -> ERROR), send_message(B ok)] -> unrelated read error MUST NOT cancel send_message!
                # Reset B to ready first so we observe B waking up cleanly
                with pb.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": _iso(t0 + 40), "content": "Back to ready"}) + "\n")
                os.utime(pb, (t0 + 40.0, t0 + 40.0))
                ad.poll(now=t0 + 40.5)
                with pa.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "PLANNER_RESPONSE",
                        "created_at": _iso(t0 + 45),
                        "content": "",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": r"C:\workspace\IdleCrews\missing.txt"}},
                            {"name": "send_message", "args": {"Recipient": cid_b, "Message": "Valid ping"}},
                        ],
                    }) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "ERROR",
                        "error": "file does not exist",
                        "created_at": _iso(t0 + 45),
                        "content": "Encountered error in step execution: file does not exist",
                    }) + "\n")
                    fh.write(json.dumps({
                        "type": "GENERIC",
                        "status": "DONE",
                        "created_at": _iso(t0 + 45),
                        "content": f'Message sent to "{cid_b}".',
                    }) + "\n")
                os.utime(pa, (t0 + 45.0, t0 + 45.0))
                crews_t5, pulses_t5 = ad.poll(now=t0 + 45.5)
                by_t5 = {c.id: c for c in crews_t5}
                self.assertEqual(by_t5[cid_a].consulting_peer_id, cid_b)
                self.assertEqual(by_t5[cid_b].zone, "working")
                self.assertTrue(any(p.kind == "ping" and p.to_id == cid_b for p in pulses_t5))

    def test_live_annotations_pbtxt_and_sqlite_summaries_zero_cache(self) -> None:
        import os
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app_root = root / "antigravity"
            brain = app_root / "brain"
            ann_dir = app_root / "annotations"
            cfg = root / "config"
            proj_cfg = root / "gemini_projects"
            ann_dir.mkdir(parents=True)
            cfg.mkdir(parents=True)
            proj_cfg.mkdir(parents=True)

            t0 = time.time()
            iso0 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0))

            cid_renamed = "c3c3c3c3-1111-1111-1111-111111111111"
            cid_outside = "d4d4d4d4-1111-2222-3333-444444444444"
            cid_thai = "e5e5e5e5-5555-6666-7777-888888888888"
            cid_prompt = "f6f6f6f6-9999-aaaa-bbbb-cccccccccccc"
            pid_studio = "99999999-aaaa-bbbb-cccc-dddddddddddd"

            # Transcripts intentionally mention another repo (AppAlpha) and have focus_title to prove live metadata wins!
            self._write_transcript(brain, cid_renamed, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>Read C:\\workspace\\AppAlpha\\foo.py</USER_REQUEST>"},
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": iso0,
                    "content": "",
                    "tool_calls": [{"name": "update_focus", "args": {"focus": "Reading recent discussions in AppAlpha"}}],
                },
            ])
            self._write_transcript(brain, cid_outside, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>Name folder C:\\workspace\\StudioApp</USER_REQUEST>"},
            ])
            self._write_transcript(brain, cid_thai, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>Thai chat</USER_REQUEST>"},
            ])
            self._write_transcript(brain, cid_prompt, [
                {"type": "USER_INPUT", "created_at": iso0, "content": "<USER_REQUEST>War room</USER_REQUEST>"},
            ])

            # Stale cache files with OLD title and WRONG project — MUST be overridden by live local metadata!
            (cfg / "session_titles_cache.json").write_text(json.dumps({cid_renamed: "Stale Old Title"}), encoding="utf-8")
            (cfg / "session_projects_cache.json").write_text(json.dumps({cid_outside: pid_studio}), encoding="utf-8")

            # Live annotations/<cid>.pbtxt (including Thai UTF-8 + escaped quote + octal UTF-8 test)
            ann_renamed = ann_dir / f"{cid_renamed}.pbtxt"
            ann_renamed.write_text('title:"Stream Helper Assistant"  last_user_view_time:{seconds:1796734652}', encoding="utf-8")
            (ann_dir / f"{cid_thai}.pbtxt").write_text('title:"ไอเดีย \\"Antigravity\\""  pinned:true', encoding="utf-8")

            # Live conversation_summaries.db in WAL mode
            db_path = app_root / "conversation_summaries.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', "
                "preview TEXT NOT NULL DEFAULT '', project_id TEXT NOT NULL DEFAULT '', "
                "workspace_uris TEXT NOT NULL DEFAULT '')"
            )
            conn.executemany(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                [
                    (cid_renamed, "Old DB Title", "Old DB Title", pid_studio, '["file:///c%3A/workspace/StudioApp"]'),
                    (cid_outside, "", "StudioApp Folder Name", "outside-of-project", ""),
                    (cid_thai, "ไอเดีย", "ไอเดีย", "outside-of-project", ""),
                    (cid_prompt, "", "You are **4. Strategist** joining a huge prompt that exceeds seventy two chars easily", pid_studio, ""),
                ],
            )
            conn.commit()
            conn.close()

            pf = PrivacyFilter(config_path=cfg / "privacy.json")
            pf.set_mode("full")
            with mock.patch("idlecrews.adapters.antigravity.get_config_dir", return_value=cfg), \
                 mock.patch("idlecrews.adapters.antigravity.get_logs_dir", return_value=root / "logs"):
                ad = AntigravityAdapter(privacy=pf, brain_dir=brain, projects_config_dir=proj_cfg)
                crews, _ = ad.poll(now=t0 + 2.0)
                by_id = {c.id: c for c in crews}

                # 1. annotations/<cid>.pbtxt beats BOTH stale cache AND focus_title; workspace_uris resolves "StudioApp"!
                self.assertEqual(by_id[cid_renamed].full_name, "Stream Helper Assistant")
                self.assertEqual(by_id[cid_renamed].project, "StudioApp")
                # 2. DB preview + outside-of-project beats stale session_projects_cache.json!
                self.assertEqual(by_id[cid_outside].full_name, "StudioApp Folder Name")
                self.assertEqual(by_id[cid_outside].project, "")
                # 3. Thai UTF-8 + escaped quotes decoded cleanly from pbtxt (and PrivacyFilter strips quotes for pill display)
                self.assertEqual(ad._read_annotation_title(app_root, cid_thai), 'ไอเดีย "Antigravity"')
                self.assertEqual(by_id[cid_thai].full_name, "ไอเดีย Antigravity")
                # 4. Raw "You are ..." prompt preview rejected cleanly (falls back to project/raw title, NOT prompt!)
                self.assertNotIn("Strategist", by_id[cid_prompt].full_name)
                # 5. Octal UTF-8 pbtxt decoder helper
                self.assertEqual(ad._decode_pbtxt_string(r"\340\271\204\340\270\227\340\270\242"), "ไทย")

                # 6. Live rename in annotations/<cid>.pbtxt updates IMMEDIATELY on next poll()!
                ann_renamed.write_text('title:"StudioApp Brainstorm"  last_user_view_time:{seconds:1796734999}', encoding="utf-8")
                os.utime(ann_renamed, (t0 + 10.0, t0 + 10.0))
                crews2, _ = ad.poll(now=t0 + 12.0)
                self.assertEqual({c.id: c for c in crews2}[cid_renamed].full_name, "StudioApp Brainstorm")


if __name__ == "__main__":
    unittest.main()
