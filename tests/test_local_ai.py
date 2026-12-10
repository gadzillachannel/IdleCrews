"""Unit tests for LocalAIAdapter (ComfyUI :8188/:8000, SD Forge :7860, Ollama, LM Studio, standby & hysteresis)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idlecrews.adapters import local_ai as local_ai_mod
from idlecrews.adapters.local_ai import LocalAIAdapter
from idlecrews.privacy import PrivacyFilter


class LocalAIAdapterTests(unittest.TestCase):
    def _make_adapter(self) -> LocalAIAdapter:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        pf = PrivacyFilter(config_path=Path(td.name) / "privacy.json")
        pf.set_mode("full")
        return LocalAIAdapter(privacy=pf)

    def test_comfyui_desktop_8000_running_and_queue_count(self) -> None:
        adapter = self._make_adapter()

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8000/queue":
                return {
                    "queue_running": [
                        [
                            0,
                            "prompt-1",
                            {
                                "4": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan_2.2_t2v_14b.safetensors"}},
                                "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "out"}},
                            },
                        ]
                    ],
                    "queue_pending": [[1, "p2", {}], [2, "p3", {}]],
                }
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8000}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)

        self.assertEqual(len(crews), 1)
        c = crews[0]
        self.assertEqual(c.zone, "working")
        self.assertEqual(c.activity, "generating")
        self.assertEqual(c.project, "ComfyUI")
        self.assertIn("Wan 2.2", c.name)
        self.assertIn("(+2 q)", c.detail)

    def test_comfyui_empty_queue_stays_standby_ready_no_empty_card_loop(self) -> None:
        adapter = self._make_adapter()

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8188/queue":
                return {"queue_running": [], "queue_pending": []}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)

        self.assertEqual(len(crews), 1)
        self.assertEqual(crews[0].zone, "ready")
        self.assertEqual(crews[0].project, "ComfyUI")
        self.assertIn("standby", crews[0].detail.lower())

    def test_sd_webui_forge_7860_progress_and_steps(self) -> None:
        adapter = self._make_adapter()

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:7860/sdapi/v1/progress?skip_current_image=true":
                return {
                    "progress": 0.65,
                    "state": {"job_count": 1, "sampling_step": 13, "sampling_steps": 20},
                }
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({7860}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)

        self.assertEqual(len(crews), 1)
        c = crews[0]
        self.assertEqual(c.zone, "working")
        self.assertEqual(c.project, "SD Forge")
        self.assertAlmostEqual(c.progress_pct or 0.0, 0.65, places=2)
        self.assertIn("13/20", c.detail)

    def test_ollama_running_and_two_strike_miss_hysteresis(self) -> None:
        adapter = self._make_adapter()

        def fake_up(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:11434/api/ps":
                return {"models": [{"name": "qwen2.5-coder:14b"}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_up):
            adapter._probe_worker_thread({11434}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)
        self.assertEqual(len(crews), 1)
        self.assertEqual(crews[0].zone, "working")
        self.assertEqual(crews[0].project, "Ollama")

        # 1st miss -> keeps crew working via 2-strike hysteresis
        with mock.patch.object(local_ai_mod, "_http_get_json", return_value=None):
            adapter._probe_worker_thread({11434}, now=1004.0)
            adapter._last_check_at = 1004.0
            crews1, _ = adapter.poll(now=1004.5)
            self.assertEqual(len(crews1), 1)
            self.assertEqual(crews1[0].zone, "working")
            # 2nd consecutive miss -> transitions cleanly to ready
            adapter._probe_worker_thread({11434}, now=1008.0)
            adapter._last_check_at = 1008.0
            crews2, _ = adapter.poll(now=1008.5)
            self.assertEqual(len(crews2), 1)
            self.assertEqual(crews2[0].zone, "ready")

    def test_distinct_colors_for_different_runtimes(self) -> None:
        adapter = self._make_adapter()

        def fake_multi(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8188/queue":
                return {"queue_running": [], "queue_pending": []}
            if url == "http://127.0.0.1:11434/api/ps":
                return {"models": [{"name": "llama3.2:latest"}]}
            if url == "http://127.0.0.1:7860/sdapi/v1/progress?skip_current_image=true":
                return {"progress": 0.0, "state": {"job_count": 0}}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_multi):
            adapter._probe_worker_thread({8188, 11434, 7860}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)

        self.assertEqual(len(crews), 3)
        colors = {c.color_index for c in crews}
        self.assertEqual(len(colors), 3)

    def test_kijai_wan2_2_primary_loader_priority_and_safe_mode(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        pf_safe = PrivacyFilter(config_path=Path(td.name) / "privacy.json")
        pf_safe.set_mode("safe")
        adapter = LocalAIAdapter(privacy=pf_safe)

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8188/queue":
                return {
                    "queue_running": [
                        [
                            0,
                            "p-kijai",
                            {
                                "1": {"class_type": "LoraLoader", "inputs": {"lora_name": "detail_tweaker.safetensors"}},
                                "2": {"class_type": "UNETLoader", "inputs": {"unet_name": "Wan2_2-T2V-A14B-HIGH_fp8.safetensors"}},
                            },
                        ]
                    ],
                    "queue_pending": [],
                }
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)
        self.assertEqual(len(crews), 1)
        self.assertIn("Wan 2.2", crews[0].name)
        self.assertEqual(crews[0].detail, "GPU rendering (1 job)")

        # Transition to standby -> MUST reset stale active model name back to clean "ComfyUI"
        with mock.patch.object(local_ai_mod, "_http_get_json", return_value={"queue_running": [], "queue_pending": []}):
            adapter._probe_worker_thread({8188}, now=1005.0)
            adapter._last_check_at = 1005.0
            crews_idle, _ = adapter.poll(now=1005.5)
        self.assertEqual(crews_idle[0].name, "ComfyUI")
        self.assertEqual(crews_idle[0].zone, "ready")

    def test_lmstudio_kobold_llamacpp_strict_probes(self) -> None:
        adapter = self._make_adapter()

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:1234/api/v0/models":
                return {"data": [{"id": "qwen2.5-7b-instruct", "state": "loaded"}]}
            if url == "http://127.0.0.1:5001/api/v1/model":
                return {"result": "koboldcpp/mistral-7b.gguf"}
            if url == "http://127.0.0.1:8080/props":
                # Non-llama.cpp JSON on :8080 MUST be ignored!
                return {"app": "unrelated-dev-server"}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({1234, 5001, 8080}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)
        projs = {c.project for c in crews}
        self.assertEqual(projs, {"LM Studio", "KoboldCPP"})

    def test_sdwebui_gradio_config_fallback_without_api_flag(self) -> None:
        adapter = self._make_adapter()
        seen_max_bytes: list[int] = []

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if "/sdapi/v1/progress" in url:
                local_ai_mod._HTTP_TLS.status = 404
                return None
            if url.endswith("/config"):
                local_ai_mod._HTTP_TLS.status = 200
                seen_max_bytes.append(max_bytes)
                return {"title": "Stable Diffusion WebUI Forge", "components": [{"id": 1, "props": {"label": "txt2img"}}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({7860}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews, _ = adapter.poll(now=1000.5)
        self.assertEqual(len(crews), 1)
        self.assertEqual(crews[0].project, "SD Forge")
        self.assertEqual(crews[0].zone, "ready")
        self.assertTrue(seen_max_bytes and seen_max_bytes[0] >= 4_000_000)

    def test_lmstudio_v04_api_v1_models_standby_and_loaded(self) -> None:
        adapter = self._make_adapter()

        # 1) LM Studio 0.4+ with 0 loaded_instances (even when models exist on disk) -> MUST be standby (ready)!
        def fake_idle(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:1234/api/v1/models":
                return {"models": [{"key": "qwen2.5-coder-7b", "loaded_instances": []}]}
            if url == "http://127.0.0.1:1234/v1/models":
                return {"data": [{"id": "qwen2.5-coder-7b"}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_idle):
            adapter._probe_worker_thread({1234}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews_idle, _ = adapter.poll(now=1000.5)
        self.assertEqual(len(crews_idle), 1)
        self.assertEqual(crews_idle[0].project, "LM Studio")
        self.assertEqual(crews_idle[0].zone, "ready")

        # 2) Model loaded in loaded_instances -> working!
        def fake_loaded(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:1234/api/v1/models":
                return {"models": [{"key": "qwen2.5-coder-7b", "loaded_instances": [{"id": "inst-1"}]}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_loaded):
            adapter._probe_worker_thread({1234}, now=1005.0)
            adapter._last_check_at = 1005.0
            crews_busy, _ = adapter.poll(now=1005.5)
        self.assertEqual(len(crews_busy), 1)
        self.assertEqual(crews_busy[0].zone, "working")
        self.assertIn("qwen", crews_busy[0].name.lower())

    def test_llamacpp_and_koboldcpp_idle_vs_active(self) -> None:
        adapter = self._make_adapter()

        def fake_idle(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8080/props":
                return {"model_path": "qwen2.5-3b.gguf", "default_generation_settings": {}}
            if url == "http://127.0.0.1:8080/slots":
                return [{"id": 0, "is_processing": False, "state": 0}]
            if url == "http://127.0.0.1:5001/api/v1/model":
                return {"result": "koboldcpp/mistral-7b.gguf"}
            if url == "http://127.0.0.1:5001/api/extra/generate/check":
                return {"results": [{"text": ""}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_idle):
            adapter._probe_worker_thread({8080, 5001}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews_idle, _ = adapter.poll(now=1000.5)
        by_p = {c.project: c for c in crews_idle}
        self.assertEqual(by_p["llama.cpp"].zone, "ready")
        self.assertEqual(by_p["KoboldCPP"].zone, "ready")

        def fake_busy(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8080/props":
                return {"model_path": "qwen2.5-3b.gguf", "default_generation_settings": {}}
            if url == "http://127.0.0.1:8080/slots":
                return [{"id": 0, "is_processing": True, "state": 1}]
            if url == "http://127.0.0.1:5001/api/v1/model":
                return {"result": "koboldcpp/mistral-7b.gguf"}
            if url == "http://127.0.0.1:5001/api/extra/generate/check":
                return {"results": [{"text": "Hello world..."}]}
            return None

        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_busy):
            adapter._probe_worker_thread({8080, 5001}, now=1005.0)
            adapter._last_check_at = 1005.0
            crews_busy, _ = adapter.poll(now=1005.5)
        by_p2 = {c.project: c for c in crews_busy}
        self.assertEqual(by_p2["llama.cpp"].zone, "working")
        self.assertEqual(by_p2["KoboldCPP"].zone, "working")

    def test_comfyui_fast_turbo_job_caught_via_history_without_cold_false_positive(self) -> None:
        adapter = self._make_adapter()
        hist_state = {
            "data": {
                "old-job-0": {
                    "prompt": [1, "old-job-0", {"4": {"inputs": {"ckpt_name": "sdxl_base.safetensors"}}}],
                    "status": {"completed": True, "status_str": "success"},
                }
            }
        }

        def fake_get(url: str, timeout: float = 0.5, max_bytes: int = 524288):
            if url == "http://127.0.0.1:8188/queue":
                return {"queue_running": [], "queue_pending": []}
            if url == "http://127.0.0.1:8188/history?max_items=1":
                return hist_state["data"]
            return None

        # 1) Cold start with pre-existing old history -> MUST stay standby (ZERO false positive!)
        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1000.0)
            adapter._last_check_at = 1000.0
            crews0, _ = adapter.poll(now=1000.5)
        self.assertEqual(len(crews0), 1)
        self.assertEqual(crews0[0].zone, "ready")
        self.assertEqual(crews0[0].tasks_done, 0)

        # 2) Fast 1-second Turbo job starts & completes between /queue polls -> caught via /history!
        hist_state["data"] = {
            "fast-job-1": {
                "prompt": [2, "fast-job-1", {"4": {"inputs": {"unet_name": "z_image_turbo_bf16.safetensors"}}}],
                "status": {"completed": True, "status_str": "success"},
            }
        }
        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1004.0)
            adapter._last_check_at = 1004.0
            crews1, _ = adapter.poll(now=1004.5)
        self.assertEqual(len(crews1), 1)
        self.assertEqual(crews1[0].zone, "working")
        self.assertEqual(crews1[0].activity, "generating")
        self.assertIn("z_image_turbo", crews1[0].full_name.lower())

        # 3) Next poll with same history ID -> settles cleanly back to ready & increments tasks_done!
        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1008.0)
            adapter._last_check_at = 1008.0
            crews2, _ = adapter.poll(now=1008.5)
        self.assertEqual(crews2[0].zone, "ready")
        self.assertEqual(crews2[0].tasks_done, 1)

        # 4) Failed/errored ComfyUI job in /history MUST NOT trigger active or increment tasks_done!
        hist_state["data"] = {
            "err-job-2": {
                "prompt": [3, "err-job-2", {"4": {"inputs": {"ckpt_name": "missing.safetensors"}}}],
                "status": {"completed": False, "status_str": "error"},
            }
        }
        with mock.patch.object(local_ai_mod, "_http_get_json", side_effect=fake_get):
            adapter._probe_worker_thread({8188}, now=1012.0)
            adapter._last_check_at = 1012.0
            crews3, _ = adapter.poll(now=1012.5)
        self.assertEqual(crews3[0].zone, "ready")
        self.assertEqual(crews3[0].tasks_done, 1)

    def test_http_get_json_accepts_real_json_arrays_for_llamacpp_slots(self) -> None:
        import http.server
        import json as _json
        import threading

        class _SlotsHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = _json.dumps([{"id": 0, "is_processing": False, "state": 0}]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlotsHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = local_ai_mod._http_get_json(f"http://127.0.0.1:{srv.server_address[1]}/slots", timeout=1.0)
            self.assertIsInstance(res, list)
            self.assertEqual(res[0]["is_processing"], False)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
