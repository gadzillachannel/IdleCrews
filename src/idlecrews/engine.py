"""Core world state engine coordinating adapters, privacy filter, and resource/token telemetry."""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from idlecrews.adapters.antigravity import AntigravityAdapter
from idlecrews.adapters.claude_code import ClaudeCodeAdapter
from idlecrews.adapters.codex_cli import CodexCliAdapter
from idlecrews.adapters.demo import DemoAdapter
from idlecrews.adapters.lmstudio_chat import LMStudioChatAdapter
from idlecrews.adapters.local_ai import LocalAIAdapter
from idlecrews.adapters.webhook import WebhookAdapter
from idlecrews.i18n import SUPPORTED_LANGS, resolve_language
from idlecrews.paths import get_config_dir
from idlecrews.privacy import PrivacyFilter, PrivacyMode
from idlecrews.schema import CommPulse, WorldSnapshot
from idlecrews.telemetry import TelemetryTracker

AVATAR_THEMES = ("smart_mix", "random_mix", "explorer", "critter", "astro", "classic")
OUTFIT_MODES = ("topic", "random")
UI_THEMES = ("auto", "dark", "light")


class WorldEngine:
    """Switches cleanly between Live (Antigravity + Claude Code + Codex + Local AI + Webhook) and Demo mode."""

    def __init__(self, initial_mode: Literal["live", "demo"] = "live", style_path: Optional[Path] = None, respect_saved_mode: bool = False) -> None:
        self.mode: Literal["live", "demo"] = initial_mode
        self._respect_saved_mode = respect_saved_mode
        self.privacy = PrivacyFilter()
        self.telemetry = TelemetryTracker()
        self.live_adapter = AntigravityAdapter(privacy=self.privacy)
        self.claude_code_adapter = ClaudeCodeAdapter(privacy=self.privacy)
        self.codex_cli_adapter = CodexCliAdapter(privacy=self.privacy)
        self.lmstudio_chat_adapter = LMStudioChatAdapter(privacy=self.privacy)
        self.local_ai_adapter = LocalAIAdapter(privacy=self.privacy)
        self.webhook_adapter = WebhookAdapter(privacy=self.privacy)
        self.demo_adapter = DemoAdapter(privacy=self.privacy)
        self._pulses: List[CommPulse] = []
        self._style_path = style_path or (get_config_dir() / "style.json")
        self.avatar_theme: str = "smart_mix"
        self.outfit_mode: str = "topic"
        self.wardrobe_seed: int = 0
        self.language: str = "auto"
        self.theme: str = "auto"
        self.preferred_mode: Optional[str] = None
        self._last_source_counts: Dict[str, int] = {}
        self._minimal_id_rev: Dict[str, str] = {}
        self._load_style()
        if self._respect_saved_mode and self.preferred_mode in ("live", "demo"):
            self.mode = self.preferred_mode  # type: ignore[assignment]

    def close(self) -> None:
        """Stop background adapter I/O cleanly on server shutdown."""
        for ad in (
            self.live_adapter,
            self.claude_code_adapter,
            self.codex_cli_adapter,
            self.lmstudio_chat_adapter,
            self.local_ai_adapter,
            self.webhook_adapter,
            self.demo_adapter,
        ):
            fn = getattr(ad, "close", None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    pass

    def _load_style(self) -> None:
        try:
            if self._style_path.exists():
                raw = json.loads(self._style_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if isinstance(raw, dict):
                    t = str(raw.get("avatar_theme") or "")
                    if t in AVATAR_THEMES:
                        self.avatar_theme = t
                    m = str(raw.get("outfit_mode") or "")
                    if m in OUTFIT_MODES:
                        self.outfit_mode = m
                    lang = str(raw.get("language") or "").strip().lower()
                    if lang in SUPPORTED_LANGS:
                        self.language = lang
                    th = str(raw.get("theme") or "").strip().lower()
                    if th in UI_THEMES:
                        self.theme = th
                    pm = str(raw.get("preferred_mode") or "").strip().lower()
                    if pm in ("live", "demo"):
                        self.preferred_mode = pm
                    sv = raw.get("wardrobe_seed", 0)
                    if not isinstance(sv, bool):
                        try:
                            fv = float(sv)
                            if math.isfinite(fv):
                                self.wardrobe_seed = max(0, min(999_999, int(fv)))
                        except (TypeError, ValueError, OverflowError):
                            pass
        except Exception:
            pass

    def _save_style(self) -> None:
        tmp_path: Optional[Path] = None
        try:
            self._style_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "avatar_theme": self.avatar_theme,
                "outfit_mode": self.outfit_mode,
                "wardrobe_seed": self.wardrobe_seed,
                "language": self.language,
                "theme": self.theme,
            }
            if self.preferred_mode in ("live", "demo"):
                payload["preferred_mode"] = self.preferred_mode
            fd, tmp_str = tempfile.mkstemp(
                dir=str(self._style_path.parent),
                prefix=f".{self._style_path.name}.",
                suffix=".tmp",
            )
            tmp_path = Path(tmp_str)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, indent=2) + "\n")
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            for attempt in range(3):
                try:
                    os.replace(tmp_path, self._style_path)
                    tmp_path = None
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.03)
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def get_style(self) -> Dict[str, Any]:
        return {
            "avatar_theme": self.avatar_theme,
            "outfit_mode": self.outfit_mode,
            "wardrobe_seed": self.wardrobe_seed,
            "theme": self.theme,
        }

    def set_style(
        self,
        avatar_theme: Optional[str] = None,
        outfit_mode: Optional[str] = None,
        wardrobe_seed: Optional[Any] = None,
        shuffle: bool = False,
        theme: Optional[str] = None,
    ) -> Dict[str, Any]:
        # Validate ALL fields first into local variables so a rejected payload NEVER partially mutates state!
        new_theme = self.avatar_theme
        new_mode = self.outfit_mode
        new_seed = self.wardrobe_seed
        new_ui_theme = self.theme

        if avatar_theme is not None:
            if not isinstance(avatar_theme, str) or avatar_theme not in AVATAR_THEMES:
                raise ValueError("invalid avatar_theme")
            new_theme = avatar_theme

        if outfit_mode is not None:
            if not isinstance(outfit_mode, str) or outfit_mode not in OUTFIT_MODES:
                raise ValueError("invalid outfit_mode")
            new_mode = outfit_mode

        if theme is not None:
            if not isinstance(theme, str) or theme.strip().lower() not in UI_THEMES:
                raise ValueError("invalid theme")
            new_ui_theme = theme.strip().lower()

        if not isinstance(shuffle, bool):
            raise ValueError("invalid shuffle flag")

        if shuffle:
            new_seed = (self.wardrobe_seed + 1) % 1_000_000
        elif wardrobe_seed is not None:
            if isinstance(wardrobe_seed, bool) or not isinstance(wardrobe_seed, int):
                raise ValueError("invalid wardrobe_seed")
            if wardrobe_seed < 0 or wardrobe_seed > 999_999:
                raise ValueError("invalid wardrobe_seed")
            new_seed = wardrobe_seed

        changed = (
            new_theme != self.avatar_theme
            or new_mode != self.outfit_mode
            or new_seed != self.wardrobe_seed
            or new_ui_theme != self.theme
        )
        self.avatar_theme = new_theme
        self.outfit_mode = new_mode
        self.wardrobe_seed = new_seed
        self.theme = new_ui_theme
        if changed:
            self._save_style()
        return self.get_style()

    def get_language(self) -> Dict[str, Any]:
        return {
            "language": self.language,
            "effective_language": resolve_language(self.language),
            "supported": list(SUPPORTED_LANGS),
        }

    def set_language(self, lang: object) -> Dict[str, Any]:
        if not isinstance(lang, str):
            raise ValueError("invalid language")
        low = lang.strip().lower()
        if low not in SUPPORTED_LANGS:
            raise ValueError("invalid language")
        if low != self.language:
            self.language = low
            self._save_style()
        return self.get_language()

    @staticmethod
    def should_wake_live_for_event(res: dict, data: dict) -> bool:
        """True when a webhook event should auto-switch Studio from Demo Mode back to Live Mode."""
        return bool(
            res.get("ok") is True
            and not res.get("removed")
            and "retired_children" not in res
            and data.get("keep_mode") is not True
        )

    def ingest_event(self, data: dict) -> dict:
        res = self.webhook_adapter.ingest_event(data)
        # Never silently swallow real webhook events when user left Studio in Demo Mode
        # (but do NOT wake Demo Mode on remove or retire_children_of cleanup calls!)
        if self.mode == "demo" and self.should_wake_live_for_event(res, data):
            self.set_mode("live", persist=False, clear_webhook_pulses=False)
            res["switched_to_live"] = True
        return res

    def set_mode(
        self,
        mode: Literal["live", "demo"],
        persist: bool = False,
        clear_webhook_pulses: bool = True,
    ) -> None:
        if mode in ("live", "demo"):
            changed = mode != self.mode
            self.mode = mode
            if changed:
                self._pulses.clear()
                if clear_webhook_pulses:
                    self.webhook_adapter.clear_pulses()
                if mode == "demo" and hasattr(self.demo_adapter, "reset"):
                    self.demo_adapter.reset()
            if persist and self.preferred_mode != mode:
                self.preferred_mode = mode
                self._save_style()

    def get_detected_tools(self) -> Dict[str, Any]:
        """Read-only environment summary of installed AI tools & active local GPU servers."""
        ag_dirs = getattr(self.live_adapter, "brain_dirs", None) or [self.live_adapter.brain_dir]
        ag_installed = any(d.exists() or d.parent.exists() for d in ag_dirs)
        claude_installed = self.claude_code_adapter.is_installed()
        codex_installed = self.codex_cli_adapter.is_installed()
        cursor_hooks_file = Path.home() / ".cursor" / "hooks.json"
        cursor_hook_installed = False
        try:
            if cursor_hooks_file.is_file():
                htxt = cursor_hooks_file.read_text(encoding="utf-8", errors="ignore")
                cursor_hook_installed = ("cursor_hook.py" in htxt) or ("cursor_hook.ps1" in htxt)
        except OSError:
            cursor_hook_installed = False
        local_servers = self.local_ai_adapter.get_detected_servers()
        tools = [
            {"id": "antigravity", "label": "Antigravity", "active": ag_installed},
            {"id": "claude_code", "label": "Claude Code", "active": claude_installed},
            {"id": "codex_cli", "label": "Codex CLI", "active": codex_installed},
            {"id": "cursor", "label": "Grok Build (Cursor)", "active": cursor_hook_installed},
            {"id": "comfyui", "label": "ComfyUI", "active": "comfyui" in local_servers},
            {"id": "sd_webui", "label": "SD Forge", "active": "sd_webui" in local_servers},
            {"id": "ollama", "label": "Ollama", "active": "ollama" in local_servers},
            {"id": "lmstudio", "label": "LM Studio", "active": ("lmstudio" in local_servers) or self.lmstudio_chat_adapter.is_installed()},
        ]
        if "koboldcpp" in local_servers:
            tools.append({"id": "koboldcpp", "label": "KoboldCPP", "active": True})
        if "llamacpp" in local_servers:
            tools.append({"id": "llamacpp", "label": "llama.cpp", "active": True})
        from idlecrews.paths import get_repo_root, is_frozen
        import os as _os
        import shutil as _shutil
        import sys as _sys

        _repo_root = get_repo_root()
        _cli_installed = bool(
            _os.environ.get("IDLECREWS_MAC_OVERLAY_BIN")
            or _os.environ.get("IDLECREWS_HOMEBREW_OPT")
            or (
                not (_repo_root / "examples" / "cursor_hook.py").is_file()
                and bool(_shutil.which("idlecrews"))
            )
        )

        return {
            "ok": True,
            "tools": tools,
            "antigravity": ag_installed,
            "claude_code": claude_installed,
            "codex_cli": codex_installed,
            "cursor": cursor_hook_installed,
            "platform": _sys.platform,
            "frozen": is_frozen(),
            "cli_installed": _cli_installed,
            "local_ai_servers": local_servers,
            "active_sources": dict(self._last_source_counts),
        }

    def set_privacy_mode(self, mode: PrivacyMode) -> None:
        self.privacy.set_mode(mode)

    def rename_session(self, session_id: str, alias: str) -> None:
        real_sid = getattr(self, "_minimal_id_rev", {}).get(session_id, session_id)
        self.privacy.set_session_alias(real_sid, alias)

    def update_ui_metrics(self, draw_ms: float, fps: float, prims: int) -> None:
        self.telemetry.update_ui_metrics(draw_ms=draw_ms, fps=fps, prims=prims)

    def trigger_demo(self, action: str) -> None:
        if self.mode != "demo":
            self.set_mode("demo")
        self.demo_adapter.trigger_action(action)

    def tick(self, now: Optional[float] = None) -> WorldSnapshot:
        custom_now = now is not None
        wall_now = now if custom_now else time.time()
        now_arg = now if custom_now else None
        self.privacy.reload_if_changed()
        start_privacy_mode = self.privacy.mode
        adapter = self.live_adapter if self.mode == "live" else self.demo_adapter
        t0 = time.perf_counter()
        crews, new_pulses = adapter.poll(now_arg)
        if self.mode == "live":
            merged_by_id: Dict[str, Any] = {c.id: c for c in crews}
            all_pulses = list(new_pulses)

            for sub_ad in (self.claude_code_adapter, self.codex_cli_adapter, self.lmstudio_chat_adapter, self.local_ai_adapter):
                s_crews, s_pulses = sub_ad.poll(now_arg)
                for c in s_crews:
                    if self.webhook_adapter.is_recently_removed(c.id, c.updated_at, now=wall_now):
                        continue
                    if (
                        c.is_subagent
                        and c.parent_id
                        and self.webhook_adapter.is_recently_removed(c.parent_id, c.updated_at, now=wall_now)
                    ):
                        continue
                    merged_by_id[c.id] = c
                if s_pulses:
                    all_pulses.extend(s_pulses)

            wh_crews, wh_pulses = self.webhook_adapter.poll(now_arg)
            for c in wh_crews:
                existing = merged_by_id.get(c.id)
                if existing is not None:
                    # Merge: keep richer transcript tokens/model/progress/counters/title if webhook has defaults,
                    # while letting fresher hook win status — and never override a decayed native ready state with stale working,
                    # nor let an older/decayed webhook ready state clobber a freshly working native session!
                    stale_wh_override = (
                        existing.zone == "ready"
                        and c.zone == "working"
                        and ((wall_now - c.updated_at) > 60.0 or c.updated_at <= existing.updated_at + 1.0)
                    )
                    stale_ready_clobber = (
                        existing.zone != "ready"
                        and c.zone == "ready"
                        and c.updated_at <= existing.updated_at
                    )
                    if c.updated_at >= existing.updated_at and not stale_wh_override and not stale_ready_clobber:
                        if not c.context_tokens and existing.context_tokens:
                            c.context_tokens = existing.context_tokens
                        if not c.total_input_tokens and existing.total_input_tokens:
                            c.total_input_tokens = existing.total_input_tokens
                        if not c.total_output_tokens and existing.total_output_tokens:
                            c.total_output_tokens = existing.total_output_tokens
                        if not c.total_cache_read_tokens and existing.total_cache_read_tokens:
                            c.total_cache_read_tokens = existing.total_cache_read_tokens
                        if not c.model and existing.model:
                            c.model = existing.model
                        if c.progress_pct is None and existing.progress_pct is not None:
                            c.progress_pct = existing.progress_pct
                            c.progress_done = existing.progress_done
                            c.progress_total = existing.progress_total
                        c.tasks_done = max(c.tasks_done, existing.tasks_done)
                        c.turn_steps = max(c.turn_steps, existing.turn_steps)
                        if existing.turn_started_at and (not c.turn_started_at or c.turn_started_at > existing.turn_started_at):
                            c.turn_started_at = existing.turn_started_at
                        if existing.last_user_input_at and existing.last_user_input_at > c.last_user_input_at:
                            c.last_user_input_at = existing.last_user_input_at
                        if (
                            (c.name.startswith("Claude · ") or c.name == "Subagent")
                            and existing.name
                            and not existing.name.startswith("Claude · ")
                            and existing.name != "Subagent"
                        ):
                            c.name = existing.name
                            c.full_name = existing.full_name
                        merged_by_id[c.id] = c
                else:
                    merged_by_id[c.id] = c
            if wh_pulses:
                all_pulses.extend(wh_pulses)

            crews = list(merged_by_id.values())
            crews.sort(key=lambda c: (c.is_subagent, c.project or "zzz", c.id))
            new_pulses = all_pulses
        poll_ms = (time.perf_counter() - t0) * 1000.0

        src_counts: Dict[str, int] = {}
        for c in crews:
            src_counts[c.source] = src_counts.get(c.source, 0) + 1
        self._last_source_counts = src_counts
        if self.mode == "demo":
            effective_source = "demo"
        elif len(src_counts) == 1:
            effective_source = next(iter(src_counts.keys()))
        elif len(src_counts) > 1:
            effective_source = "multi"
        else:
            effective_source = "live"

        # Expire pulses past TTL AND expire if wall-clock jumped backward >5s (prevents frozen pulses!)
        self._pulses = [p for p in self._pulses if -5.0 <= (wall_now - p.created_at) < p.ttl]
        self._pulses.extend(new_pulses)
        if len(self._pulses) > 48:
            self._pulses = self._pulses[-48:]

        eff_privacy_mode = self.privacy.mode
        if eff_privacy_mode == "minimal":
            # Strip ALL raw caller/peer/parent IDs, runtimes, tools, and vendor sources over /api/state & /api/stream in Minimal mode
            id_map: Dict[str, str] = {}
            rev_map: Dict[str, str] = {}
            pulse_id_map: Dict[str, str] = {}
            with self.privacy._lock:
                def _anon_captain(raw_id: str) -> str:
                    if not raw_id:
                        return ""
                    if raw_id not in id_map:
                        id_map[raw_id] = f"crew-{self.privacy._slot_for_session(raw_id)}"
                    return id_map[raw_id]

                def _anon_subagent(raw_id: str) -> str:
                    if not raw_id:
                        return ""
                    if raw_id not in id_map:
                        id_map[raw_id] = f"sub-{self.privacy._slot_for_subagent(raw_id)}"
                    return id_map[raw_id]

                def _anon_local(raw_id: str) -> str:
                    if not raw_id:
                        return ""
                    if raw_id not in id_map:
                        id_map[raw_id] = f"local-{self.privacy._slot_for_local(raw_id)}"
                    return id_map[raw_id]

                def _anon_ref(raw_id: str, prefer_subagent: bool = False) -> str:
                    """Anonymize relational/pulse endpoints without letting ephemeral refs burn Captain slots."""
                    if not raw_id:
                        return ""
                    if raw_id in id_map:
                        return id_map[raw_id]
                    if prefer_subagent and raw_id in self.privacy._subagent_slots:
                        id_map[raw_id] = f"sub-{self.privacy._slot_for_subagent(raw_id)}"
                    elif raw_id in self.privacy._session_slots:
                        id_map[raw_id] = f"crew-{self.privacy._slot_for_session(raw_id)}"
                    elif raw_id in self.privacy._subagent_slots:
                        id_map[raw_id] = f"sub-{self.privacy._slot_for_subagent(raw_id)}"
                    elif raw_id in self.privacy._local_slots:
                        id_map[raw_id] = f"local-{self.privacy._slot_for_local(raw_id)}"
                    elif prefer_subagent:
                        id_map[raw_id] = f"sub-{self.privacy._slot_for_subagent(raw_id)}"
                    else:
                        id_map[raw_id] = f"ref-{self.privacy._slot_for_ref(raw_id)}"
                    return id_map[raw_id]

                # Pass 1: assign primary anonymized IDs strictly by lifecycle (Captains / Subagents / Local AI)
                for c in crews:
                    if c.is_subagent:
                        anon = _anon_subagent(c.id)
                    elif c.source == "local_ai":
                        anon = _anon_local(c.id)
                    else:
                        anon = _anon_captain(c.id)
                    if anon:
                        rev_map[anon] = c.id
                # Pass 2: resolve relational links (active entities are already mapped above)
                for c in crews:
                    if c.parent_id:
                        _anon_ref(c.parent_id)
                    if c.consulting_peer_id:
                        _anon_ref(c.consulting_peer_id)
                    if c.answering_peer_id:
                        _anon_ref(c.answering_peer_id)
                # Pass 3: anonymize pulses with isolated pulse counter & ref resolver
                for p in self._pulses:
                    if p.id and p.id not in pulse_id_map:
                        pulse_id_map[p.id] = f"p-{self.privacy._slot_for_pulse(p.id)}"
                    if p.from_id:
                        _anon_ref(p.from_id, prefer_subagent=(p.kind == "report"))
                    if p.to_id and p.to_id != "ARCHIVE":
                        _anon_ref(p.to_id, prefer_subagent=(p.kind == "spawn"))
            self._minimal_id_rev = rev_map
            san_crews = []
            san_src_counts: Dict[str, int] = {}
            for c in crews:
                mc = type(c)(**c.to_dict())
                mc.id = id_map.get(c.id, "")
                if mc.parent_id:
                    mc.parent_id = id_map.get(mc.parent_id, "")
                if mc.consulting_peer_id:
                    mc.consulting_peer_id = id_map.get(mc.consulting_peer_id, "")
                if mc.answering_peer_id:
                    mc.answering_peer_id = id_map.get(mc.answering_peer_id, "")
                is_local = (c.source == "local_ai" and not mc.is_subagent)
                if is_local:
                    mc.name = "Local AI"
                    mc.full_name = "Local AI"
                elif start_privacy_mode != "minimal":
                    # Guard against mid-tick external privacy.json reload flipping safe/full -> minimal
                    mc.name = self.privacy.sanitize_session_name(
                        c.id, "", is_subagent=mc.is_subagent, role=c.role, expanded=False
                    )
                    mc.full_name = mc.name
                if start_privacy_mode != "minimal":
                    if mc.project:
                        with self.privacy._lock:
                            already_min_proj = mc.project in self.privacy._project_slots.values()
                        if not already_min_proj:
                            mc.project = self.privacy.sanitize_project(mc.project)
                    mc.detail = self.privacy.sanitize_detail(mc.activity, mc.detail)
                mc.source = "local_ai" if is_local else "agent"
                mc.tool = "local_ai" if is_local else "agent"
                mc.role = "subagent" if mc.is_subagent else "captain"
                mc.model = ""
                san_src_counts[mc.source] = san_src_counts.get(mc.source, 0) + 1
                san_crews.append(mc)
            crews = san_crews
            if self.mode == "demo":
                effective_source = "demo"
            elif len(san_src_counts) == 1:
                effective_source = next(iter(san_src_counts.keys()))
            elif len(san_src_counts) > 1:
                effective_source = "multi"
            else:
                effective_source = "live"
            san_pulses = []
            for p in self._pulses:
                np = type(p)(
                    id=pulse_id_map.get(p.id, "p-0"),
                    from_id=(id_map.get(p.from_id, "") if p.from_id else ""),
                    to_id=("ARCHIVE" if p.to_id == "ARCHIVE" else (id_map.get(p.to_id, "") if p.to_id else "")),
                    kind=p.kind,
                    label=("Past Log" if p.to_id == "ARCHIVE" else ("handoff" if p.kind in ("ask_live", "message") else p.kind)),
                    created_at=p.created_at,
                    ttl=p.ttl,
                )
                san_pulses.append(np)
            out_pulses = san_pulses
        else:
            self._minimal_id_rev.clear()
            out_pulses = list(self._pulses)

        active_count = sum(1 for c in crews if c.zone == "working")
        subagent_count = sum(1 for c in crews if c.is_subagent)
        tele = self.telemetry.sample(crews=crews, poll_ms=poll_ms, mode=self.mode, now=now_arg)
        if eff_privacy_mode != "full" and isinstance(tele, dict) and tele.get("log_file"):
            tele = dict(tele)
            tele["log_file"] = "logs/telemetry.jsonl"

        return WorldSnapshot(
            mode=self.mode,
            timestamp=wall_now,
            crews=crews,
            pulses=out_pulses,
            stats={
                "total": len(crews),
                "active": active_count,
                "subagents": subagent_count,
                "source": effective_source,
                "privacy_mode": eff_privacy_mode,
                "avatar_theme": self.avatar_theme,
                "outfit_mode": self.outfit_mode,
                "wardrobe_seed": self.wardrobe_seed,
                "language": self.language,
                "effective_language": resolve_language(self.language),
                "theme": self.theme,
            },
            telemetry=tele,
        )
