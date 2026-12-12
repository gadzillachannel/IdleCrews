"""Unit tests for IdleCrews privacy sanitization & Thai grapheme truncation."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from idlecrews.engine import WorldEngine
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewMember


class PrivacyTests(unittest.TestCase):
    def _make_pf(self, mode: str) -> PrivacyFilter:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        pf = PrivacyFilter(config_path=Path(td.name) / "privacy.json")
        pf.set_mode(mode)
        return pf

    def test_full_mode_redacts_secrets_paths_ips_phones_and_ports(self) -> None:
        pf = self._make_pf("full")
        # Construct synthetic test fixtures dynamically so static secret scanners do not false-positive
        fake_openai = "sk-" + "proj-" + "1234567890abcdef123456"
        fake_stripe = "sk_" + "live_" + "51AbCdEfGhIjKlMnOpQrStUvWx"
        fake_whsec = "whsec" + "_" + "1234567890abcdef1234"
        fake_hf = "hf" + "_" + "AbCdEfGhIjKlMnOpQrStUvWxYz"
        self.assertNotIn("sk-proj-", pf.sanitize_detail("coding", f"Using key {fake_openai}"))
        self.assertNotIn("sk_live_", pf.sanitize_detail("coding", f"Stripe {fake_stripe}"))
        self.assertNotIn("whsec_", pf.sanitize_detail("coding", f"Hook {fake_whsec}"))
        self.assertNotIn("hf_", pf.sanitize_detail("coding", f"Token {fake_hf}"))
        self.assertNotIn("postgres://", pf.sanitize_detail("coding", "DB postgres://admin:s3cr3t@db.prod:5432/app"))
        self.assertNotIn("192.168.1.44", pf.sanitize_detail("coding", "Connecting to 192.168.1.44:8188"))
        self.assertNotIn("081-234-5678", pf.sanitize_detail("coding", "Call 081-234-5678 now"))
        self.assertNotIn("555-123-4567", pf.sanitize_detail("coding", "Call +1-555-123-4567 now"))
        self.assertNotIn("+", pf.sanitize_detail("coding", "Call +1-555-123-4567 now"))
        self.assertNotIn("db.internal:5432", pf.sanitize_detail("coding", "Querying db.internal:5432"))
        self.assertNotIn("Alice", pf.sanitize_detail("coding", "Editing C:\\Users\\Alice\\.env"))
        self.assertNotIn("Antigravity.app", pf.sanitize_detail("coding", "Inspecting /Applications/Antigravity.app/Contents/MacOS/Electron"))
        self.assertNotIn("Visual Studio Code.app", pf.sanitize_detail("coding", "Opened /Applications/Visual Studio Code.app"))
        self.assertNotIn("run.sh", pf.sanitize_detail("coding", "Running /Applications/Utilities/run.sh"))
        # Normal prose mentioning Applications must NOT be over-redacted
        self.assertIn("Applications", pf.sanitize_detail("coding", "Building Web Applications / APIs"))

    def test_project_and_subagent_redact_ips_ports_phones_and_keys(self) -> None:
        pf = self._make_pf("safe")
        fake_stripe = "sk_" + "live_" + "51AbCdEfGhIjKlMnOpQrStUvWx"
        self.assertNotIn("192.168.1.44", pf.sanitize_project("192.168.1.44"))
        self.assertNotIn("5432", pf.sanitize_project("db.internal:5432"))
        self.assertNotIn("081-234-5678", pf.sanitize_project("081-234-5678"))
        self.assertNotIn("192.168.1.44", pf.sanitize_session_name("sub-1", "192.168.1.44", is_subagent=True, role="custom"))
        self.assertNotIn("sk_live_", pf.sanitize_session_name("c-1", f"key {fake_stripe}"))

    def test_safe_title_preserves_four_digit_years_and_gpu_models(self) -> None:
        pf = self._make_pf("safe")
        out = pf.sanitize_session_name("s1", "RTX 4090 Q2 2026", expanded=True)
        self.assertIn("4090", out)
        self.assertIn("2026", out)

    def test_safe_mode_passthroughs_and_demo_exemption(self) -> None:
        pf = self._make_pf("safe")
        self.assertEqual(pf.sanitize_detail("local_ai", "Local GPU standby"), "Local GPU standby")
        self.assertEqual(pf.sanitize_detail("planning", "Updating plan (3/5)"), "Updating plan (3/5)")
        demo_line = "ComfyUI: wan_2.2 (+2 q)"
        self.assertEqual(pf.sanitize_detail("generating", demo_line, allow_demo=True), demo_line)
        # Minimal mode MUST still anonymize demo lines!
        pf_min = self._make_pf("minimal")
        self.assertNotEqual(pf_min.sanitize_detail("generating", demo_line, allow_demo=True), demo_line)

    def test_thai_sara_am_and_combining_marks_never_split(self) -> None:
        s = "กำลังตรวจงานหน้าน้ำพุและระบบทั้งหมด"
        for limit in range(5, len(s)):
            out = PrivacyFilter._thai_safe_trim(s, limit)
            body = out[:-1] if out.endswith("…") else out
            if body:
                # Must never drop Sara Am leaving bare tone mark at the end
                self.assertFalse(body[-1] in ("\u0e48", "\u0e49", "\u0e4a", "\u0e4b", "\u0e31") and s[len(body)] == "\u0e33")
            self.assertLessEqual(len(out), limit)

    def test_minimal_mode_anonymizes_session_and_project(self) -> None:
        pf = self._make_pf("minimal")
        self.assertEqual(pf.sanitize_session_name("sess-1", "SecretClientRepo"), "Crew #1")
        self.assertEqual(pf.sanitize_project("SecretClientRepo"), "Project A")
        self.assertEqual(pf.sanitize_model("google/gemma-4-e4b"), "")

    def test_sanitize_model_redacts_sensitive_underscore_words_and_emails(self) -> None:
        pf = self._make_pf("safe")
        self.assertEqual(pf.sanitize_model("google/gemma-4-e4b"), "google/gemma-4-e4b")
        self.assertEqual(pf.sanitize_model("claude-sonnet-4-6"), "claude-sonnet-4-6")
        self.assertEqual(pf.sanitize_model("my_secret_lora"), "Local Model")
        self.assertEqual(pf.sanitize_model("client_tax_model"), "Local Model")
        self.assertNotIn("user@corp.com", pf.sanitize_model("user@corp.com-model"))

    def test_high_cardinality_subagents_pulses_local_ai_never_inflate_or_evict_captains(self) -> None:
        """2,500+ ephemeral subagents, pulses, unmapped refs, and local stations must NEVER inflate or evict Captain Crew #N."""
        pf = self._make_pf("minimal")
        # 1. Seed 3 resting Captains
        self.assertEqual(pf.sanitize_session_name("cap-1", "Room A"), "Crew #1")
        self.assertEqual(pf.sanitize_session_name("cap-2", "Room B"), "Crew #2")
        self.assertEqual(pf.sanitize_session_name("cap-3", "Room C"), "Crew #3")

        # 2. Local AI pedestals must NOT steal Captain slots (in minimal OR safe mode!)
        self.assertEqual(
            pf.sanitize_session_name("local-comfyui", "ComfyUI · GPU", is_local_station=True, role="artist"),
            "Local AI",
        )
        self.assertEqual(
            pf.sanitize_session_name("local-lmstudio", "LM · gemma", is_local_station=True, role="gpu"),
            "Local AI",
        )
        pf.set_mode("safe")
        self.assertEqual(
            pf.sanitize_session_name("local-ollama", "Ollama · llama3", is_local_station=True, role="gpu"),
            "Ollama · llama3",
        )
        self.assertEqual(
            pf.sanitize_session_name("local-secret", "my_secret_model", is_local_station=True, role="gpu"),
            "Local AI",
        )
        pf.set_mode("minimal")

        # 3. Pump 2,500 ephemeral subagents (exceeds 2,000 LRU cap!), 2,500 pulses, and 2,500 unmapped refs
        for i in range(2500):
            role = "research" if (i % 2 == 0) else "custom_worker"
            out = pf.sanitize_session_name(f"wf-sub-{i}", f"Worker {i}", is_subagent=True, role=role)
            if role == "research":
                self.assertEqual(out, "Research")
            else:
                self.assertTrue(out.startswith("Sub #"), out)
            pf._slot_for_pulse(f"pulse-{i}")
            pf._slot_for_ref(f"unmapped-peer-{i}")

        # 4. Resting Captains MUST keep exact Crew #1, #2, #3 (zero eviction, zero inflation!)
        self.assertEqual(pf.sanitize_session_name("cap-1", "Room A"), "Crew #1")
        self.assertEqual(pf.sanitize_session_name("cap-2", "Room B"), "Crew #2")
        self.assertEqual(pf.sanitize_session_name("cap-3", "Room C"), "Crew #3")
        # 5. Next brand-new Captain MUST be Crew #4 (not Crew #5004!)
        self.assertEqual(pf.sanitize_session_name("cap-4", "Room D"), "Crew #4")

        # 6. All bounded LRU stores MUST respect their upper bounds (no unbounded memory growth)
        self.assertLessEqual(len(pf._session_slots), 2000)
        self.assertLessEqual(len(pf._subagent_slots), 2000)
        self.assertLessEqual(len(pf._pulse_slots), 2000)
        self.assertLessEqual(len(pf._ref_slots), 2000)
        self.assertLessEqual(len(pf._local_slots), 128)
        self.assertEqual(pf._next_session_slot, 5)

    def test_minimal_engine_2500_subagents_pulses_retired_report_and_reclassification(self) -> None:
        """WorldEngine.tick() in minimal mode isolates Captain/Subagent/Local/Pulse/Ref lifecycles end-to-end."""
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

                now = time.time()
                cap1 = CrewMember(
                    id="raw-cap-1",
                    source="antigravity",
                    tool="antigravity",
                    name=eng.privacy.sanitize_session_name("raw-cap-1", "Cap One"),
                    full_name=eng.privacy.sanitize_session_name("raw-cap-1", "Cap One", expanded=True),
                    project="Project A",
                    zone="ready",
                    activity="idle",
                )
                cap2 = CrewMember(
                    id="raw-cap-2",
                    source="antigravity",
                    tool="antigravity",
                    name=eng.privacy.sanitize_session_name("raw-cap-2", "Cap Two"),
                    full_name=eng.privacy.sanitize_session_name("raw-cap-2", "Cap Two", expanded=True),
                    project="Project A",
                    zone="working",
                    activity="commanding",
                )
                loc1 = CrewMember(
                    id="local-lmstudio",
                    source="local_ai",
                    tool="lmstudio",
                    name=eng.privacy.sanitize_session_name("local-lmstudio", "LM Studio", is_local_station=True, role="gpu"),
                    full_name=eng.privacy.sanitize_session_name("local-lmstudio", "LM Studio", is_local_station=True, role="gpu", expanded=True),
                    project="Project B",
                    zone="ready",
                    activity="idle",
                    role="gpu",
                )

                # Simulate 2,500 ephemeral subagents & report pulses across ticks while cap1 is GENUINELY ABSENT (not refreshed in LRU!)
                wh_stub = mock.Mock()
                eng.webhook_adapter = wh_stub
                # Tick 0: register cap1, cap2, loc1
                wh_stub.poll.return_value = ([cap1, cap2, loc1], [])
                eng.tick(now=now)
                for batch in range(50):
                    subs = []
                    pulses = []
                    for j in range(50):
                        idx = batch * 50 + j
                        sid = f"raw-sub-{idx}"
                        subs.append(
                            CrewMember(
                                id=sid,
                                source="antigravity",
                                tool="antigravity",
                                name=eng.privacy.sanitize_session_name(sid, "research", is_subagent=True, role="research"),
                                full_name=eng.privacy.sanitize_session_name(sid, "research", is_subagent=True, role="research", expanded=True),
                                project="Project A",
                                zone="working",
                                activity="reading",
                                is_subagent=True,
                                parent_id="raw-cap-2",
                                role="research",
                            )
                        )
                        pulses.append(
                            CommPulse(
                                id=f"agy-p-{idx}",
                                from_id=sid,
                                to_id="raw-cap-2",
                                kind="report",
                                label="done",
                                created_at=now,
                                ttl=10.0,
                            )
                        )
                    # Omit cap1 across all 2,500 subagents & pulses to prove cap1 is NEVER evicted from _session_slots!
                    wh_stub.poll.return_value = ([cap2, loc1] + subs, pulses)
                    eng.tick(now=now)

                # Now all subagents have retired, leaving only a lingering report pulse from a retired subagent
                # AND an unseen retired subagent report pulse (simulating Safe -> Minimal switch!)
                wh_stub.poll.return_value = (
                    [cap1, cap2, loc1],
                    [
                        CommPulse(
                            id="agy-p-lingering",
                            from_id="raw-sub-2499",
                            to_id="raw-cap-2",
                            kind="report",
                            label="done",
                            created_at=now,
                            ttl=10.0,
                        ),
                        CommPulse(
                            id="agy-p-unseen-sub",
                            from_id="raw-sub-never-seen-in-minimal",
                            to_id="raw-cap-1",
                            kind="report",
                            label="done",
                            created_at=now,
                            ttl=10.0,
                        ),
                    ],
                )
                snap = eng.tick(now=now).to_dict()
                blob = json.dumps(snap)
                for forbidden in ("raw-cap-1", "raw-cap-2", "raw-sub-2499", "raw-sub-never-seen-in-minimal", "local-lmstudio", "agy-p-"):
                    self.assertNotIn(forbidden, blob, f"Raw ID leaked in minimal mode: {forbidden}")

                by_id = {c["id"]: c for c in snap["crews"]}
                self.assertIn("crew-1", by_id)
                self.assertIn("crew-2", by_id)
                self.assertIn("local-1", by_id)
                self.assertEqual(by_id["crew-1"]["name"], "Crew #1")
                self.assertEqual(by_id["crew-2"]["name"], "Crew #2")
                self.assertEqual(by_id["local-1"]["name"], "Local AI")
                self.assertEqual(eng.privacy._next_session_slot, 3, "Subagents/pulses/local_ai inflated Captain slot counter!")
                self.assertEqual(eng._minimal_id_rev.get("crew-1"), "raw-cap-1")
                self.assertEqual(eng._minimal_id_rev.get("local-1"), "local-lmstudio")

                # Verify lingering report pulses mapped from_id to sub-* (NEVER crew-*) and to_id to crew-*
                lingering = [p for p in snap["pulses"] if p["kind"] == "report"]
                self.assertTrue(len(lingering) >= 2)
                for lp in lingering[-2:]:
                    self.assertTrue(lp["from_id"].startswith("sub-"), f"Expected sub-* for report from_id, got {lp['from_id']}")
                    self.assertTrue(lp["to_id"].startswith("crew-"), f"Expected crew-* for report to_id, got {lp['to_id']}")

                # Verify mutual exclusion invariant when a session is reclassified Captain -> Subagent
                eng.privacy._slot_for_session("flip-id")
                self.assertIn("flip-id", eng.privacy._session_slots)
                eng.privacy._slot_for_subagent("flip-id")
                self.assertNotIn("flip-id", eng.privacy._session_slots)
                self.assertIn("flip-id", eng.privacy._subagent_slots)
                self.assertEqual(
                    set(eng.privacy._session_slots.keys()) & set(eng.privacy._subagent_slots.keys()),
                    set(),
                )

    def test_redteam_p1_webhook_local_ai_no_pingpong_and_tick1_raced_subagent_reclaim(self) -> None:
        """Regression for Red-Team R1 P1-1 (webhook local_ai ping-pong), P1-2 (tick-1 raced subagent early return), and P2-1 (mid-tick minimal reload)."""
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"IDLECREWS_DATA_DIR": td}):
                eng = WorldEngine(initial_mode="live")
                empty = mock.Mock()
                empty.poll.return_value = ([], [])
                eng.live_adapter = empty
                eng.claude_code_adapter = empty
                eng.codex_cli_adapter = empty
                eng.lmstudio_chat_adapter = empty
                eng.local_ai_adapter = empty

                # 1) P1-1: Real WebhookAdapter with source='local_ai' in minimal mode across 20 ticks -> ZERO ping-pong!
                eng.set_privacy_mode("minimal")
                now = time.time()
                eng.ingest_event({
                    "id": "my-gpu-1",
                    "source": "local_ai",
                    "name": "ComfyUI Worker",
                    "project": "Render Farm",
                    "activity": "local_ai",
                    "zone": "working",
                })
                seen_ids = set()
                for i in range(20):
                    snap = eng.tick(now=now + i * 0.5).to_dict()
                    self.assertEqual(len(snap["crews"]), 1)
                    mc = snap["crews"][0]
                    seen_ids.add(mc["id"])
                    self.assertEqual(mc["id"], "local-1")
                    self.assertEqual(mc["name"], "Local AI")
                    self.assertEqual(mc["full_name"], "Local AI")
                self.assertEqual(seen_ids, {"local-1"})
                self.assertEqual(eng.privacy._next_session_slot, 1, "Webhook local_ai burned Captain slot!")
                self.assertEqual(eng.privacy._next_local_slot, 2, "Webhook local_ai inflated local slot counter!")

                # 2) P1-2: Tick-1 raced Antigravity run_workflow workers in SAFE mode -> Tick-2 role='research' early return MUST evict & reclaim tip slots!
                pf = self._make_pf("safe")
                self.assertEqual(pf.sanitize_session_name("cap-real-1", "Room One"), "Room One")
                self.assertEqual(pf._next_session_slot, 2)
                for i in range(10):
                    # Tick 1 race: seen before DB wrote agent_name -> briefly classified as Captain
                    pf.sanitize_session_name(f"wf-raced-{i}", f"Draft {i}", is_subagent=False)
                self.assertEqual(pf._next_session_slot, 12)
                for i in range(10):
                    # Tick 2: hydrated as subagent with role='research' (hits early return in safe mode!)
                    self.assertEqual(
                        pf.sanitize_session_name(f"wf-raced-{i}", "research", is_subagent=True, role="research"),
                        "Research",
                    )
                for i in range(10):
                    self.assertNotIn(f"wf-raced-{i}", pf._session_slots)
                self.assertEqual(pf._next_session_slot, 2, "Tip Captain slots not reclaimed after Tick-1 raced subagents hydrated!")

                # Switch safe -> minimal with lingering report pulse from wf-raced-0 -> MUST map to sub-*, NEVER crew-*!
                pf.set_mode("minimal")
                self.assertEqual(pf.sanitize_session_name("cap-real-1", "Room One"), "Crew #1")
                self.assertEqual(pf.sanitize_session_name("cap-real-2", "Room Two"), "Crew #2")

                eng2 = WorldEngine(initial_mode="live")
                eng2.privacy = pf
                eng2.live_adapter = empty
                eng2.claude_code_adapter = empty
                eng2.codex_cli_adapter = empty
                eng2.lmstudio_chat_adapter = empty
                eng2.local_ai_adapter = empty
                wh_pulse = mock.Mock()
                wh_pulse.poll.return_value = (
                    [],
                    [CommPulse(id="agy-p-raced", from_id="wf-raced-0", to_id="cap-real-1", kind="report", label="done", created_at=now, ttl=10.0)],
                )
                eng2.webhook_adapter = wh_pulse
                snap2 = eng2.tick(now=now).to_dict()
                self.assertTrue(snap2["pulses"][0]["from_id"].startswith("sub-"), snap2["pulses"])
                self.assertEqual(snap2["pulses"][0]["to_id"], "crew-1")

                # 3) P2-1: Mid-tick external privacy.json flip safe -> minimal MUST NOT leak safe-mode names/projects/details!
                eng3 = WorldEngine(initial_mode="live")
                eng3.set_privacy_mode("safe")
                eng3.claude_code_adapter = empty
                eng3.codex_cli_adapter = empty
                eng3.lmstudio_chat_adapter = empty
                eng3.local_ai_adapter = empty
                eng3.webhook_adapter = empty

                def _poll_then_flip(_now=None):
                    c = CrewMember(
                        id="raw-mid-1",
                        source="antigravity",
                        tool="antigravity",
                        name="SecretClientTitle",
                        full_name="SecretClientTitle",
                        project="Project SecretClient",
                        zone="working",
                        activity="coding",
                        detail="Editing top_secret.py",
                    )
                    # Simulate external privacy.json switch to minimal mid-tick
                    eng3.privacy.set_mode("minimal")
                    return ([c], [])

                live_flip = mock.Mock()
                live_flip.poll.side_effect = _poll_then_flip
                eng3.live_adapter = live_flip
                snap3 = eng3.tick(now=now).to_dict()
                blob3 = json.dumps(snap3)
                for leak in ("SecretClientTitle", "SecretClient", "top_secret.py", "raw-mid-1"):
                    self.assertNotIn(leak, blob3, f"Mid-tick minimal flip leaked: {leak}")
                self.assertEqual(snap3["crews"][0]["name"], "Crew #1")
                self.assertEqual(snap3["crews"][0]["project"], "Project A")
                self.assertEqual(snap3["stats"]["privacy_mode"], "minimal")


if __name__ == "__main__":
    unittest.main()
