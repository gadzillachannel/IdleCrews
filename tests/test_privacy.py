"""Unit tests for IdleCrews privacy sanitization & Thai grapheme truncation."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from idlecrews.privacy import PrivacyFilter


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


if __name__ == "__main__":
    unittest.main()
