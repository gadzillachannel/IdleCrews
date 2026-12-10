# SPDX-License-Identifier: GPL-3.0-or-later
"""Zero-config, read-only LM Studio GUI chat watcher (~/.lmstudio/conversations/*.conversation.json).

Works even when LM Studio's Local Server (:1234) is OFF:
- Detects active LM Studio chats immediately when the user presses Enter (`userLastMessagedAt > assistantLastMessagedAt`).
- Routes the LM Studio chat character straight to the green LOCAL AI Rim Station while generating,
  then walks it back to the Center HUB the exact second generation finishes (`assistantLastMessagedAt >= userLastMessagedAt`).
- Uses strict mtime+size caching and bounded head/tail reads for giant conversations (zero AI tokens, ~0% idle CPU).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember, CrewZone

_TAIL_NUM_RE = re.compile(r'"(userLastMessagedAt|assistantLastMessagedAt)"\s*:\s*(\d+)')
_HEAD_NAME_RE = re.compile(r'"name"\s*:\s*"((?:\\.|[^"\\]){1,120})"')
_HEAD_TOK_RE = re.compile(r'"tokenCount"\s*:\s*(\d+)')
_MODEL_ID_RE = re.compile(r'"(?:indexedModelIdentifier|identifier)"\s*:\s*"((?:\\.|[^"\\]){1,120})"')


def _default_lmstudio_conversations_dir() -> Path:
    return Path.home() / ".lmstudio" / "conversations"


def _stable_color(cid: str) -> int:
    return hashlib.md5(cid.encode("utf-8")).digest()[0] % 6


def _short_model(raw: str) -> str:
    s = str(raw or "").strip().replace("\\", "/")
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s[:40]


@dataclass
class _LMChatTrack:
    crew_id: str
    path: Path
    last_mtime: float = 0.0
    last_size: int = 0
    title: str = ""
    model: str = ""
    context_tokens: int = 0
    user_ts: float = 0.0
    asst_ts: float = 0.0
    zone: CrewZone = "ready"
    activity: CrewActivity = "idle"
    raw_detail: str = "Finished & ready at hub"
    turn_started_at: float = 0.0
    last_user_input_at: float = 0.0
    updated_at: float = 0.0
    turn_steps: int = 0
    tasks_done: int = 0
    color_index: int = 0
    sensitive_prompt: bool = False


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    try:
        iv = int(val)  # type: ignore[arg-type]
        return iv if iv >= 0 else default
    except (TypeError, ValueError, OverflowError):
        return default


def _unescape_json_str(raw: str) -> str:
    if "\\" not in raw:
        return raw.strip()
    try:
        return str(json.loads(f'"{raw}"')).strip()
    except Exception:
        return raw.strip()


class LMStudioChatAdapter(AgentAdapter):
    """Read-only native watcher for LM Studio desktop chat conversations."""

    name = "lmstudio"

    def __init__(
        self,
        conversations_dir: Optional[Path] = None,
        privacy: Optional[PrivacyFilter] = None,
        lookback_seconds: float = 1800.0,
        idle_decay_seconds: float = 180.0,
        max_sessions: int = 6,
    ) -> None:
        self.conversations_dir = conversations_dir or _default_lmstudio_conversations_dir()
        self.privacy = privacy or PrivacyFilter()
        self.lookback_seconds = lookback_seconds
        self.idle_decay_seconds = idle_decay_seconds
        self.max_sessions = max_sessions
        self._tracks: Dict[str, _LMChatTrack] = {}
        self._last_discover: float = 0.0

    def is_installed(self) -> bool:
        return self.conversations_dir.exists() or self.conversations_dir.parent.exists()

    def _discover_files(self, now: float) -> List[Tuple[Path, float, int]]:
        if not self.conversations_dir.is_dir():
            return []
        cutoff = now - self.lookback_seconds
        found: List[Tuple[Path, float, int]] = []
        try:
            with os.scandir(self.conversations_dir) as it:
                for ent in it:
                    if not (ent.is_file(follow_symlinks=False) and ent.name.endswith(".conversation.json")):
                        continue
                    try:
                        st = ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    mt = min(st.st_mtime, now)
                    if mt >= cutoff:
                        found.append((Path(ent.path), mt, st.st_size))
        except OSError:
            return []
        found.sort(key=lambda x: x[1], reverse=True)
        return found[: self.max_sessions]

    def _parse_conversation(self, path: Path, size: int) -> Optional[Dict[str, object]]:
        try:
            if size <= 2_097_152:
                raw = path.read_text(encoding="utf-8", errors="ignore")
                d = json.loads(raw)
                if not isinstance(d, dict):
                    return None
                ml = d.get("lastUsedModel")
                model_id = ""
                if isinstance(ml, dict):
                    model_id = str(ml.get("identifier") or ml.get("indexedModelIdentifier") or "")
                return {
                    "name": str(d.get("name") or "").strip(),
                    "tokenCount": _safe_nonneg_int(d.get("tokenCount"), 0),
                    "user_ms": _safe_nonneg_int(d.get("userLastMessagedAt"), 0),
                    "asst_ms": _safe_nonneg_int(d.get("assistantLastMessagedAt"), 0),
                    "model": _short_model(model_id),
                }
            # Bounded head+tail fast scan for >2 MB conversations (32 KB head survives long systemPrompt!)
            with path.open("rb") as fh:
                head = fh.read(32768).decode("utf-8", errors="ignore")
                fh.seek(max(0, size - 16384))
                tail = fh.read(16384).decode("utf-8", errors="ignore")
            nums = {k: _safe_nonneg_int(v, 0) for k, v in _TAIL_NUM_RE.findall(head)}
            for k, v in _TAIL_NUM_RE.findall(tail):
                nums[k] = _safe_nonneg_int(v, 0)
            m_name = _HEAD_NAME_RE.search(head)
            m_tok = _HEAD_TOK_RE.search(head)
            m_mod = _MODEL_ID_RE.search(tail) or _MODEL_ID_RE.search(head)
            return {
                "name": _unescape_json_str(m_name.group(1)) if m_name else "",
                "tokenCount": _safe_nonneg_int(m_tok.group(1), 0) if m_tok else 0,
                "user_ms": nums.get("userLastMessagedAt", 0),
                "asst_ms": nums.get("assistantLastMessagedAt", 0),
                "model": _short_model(_unescape_json_str(m_mod.group(1)) if m_mod else ""),
            }
        except Exception:
            return None

    def _refresh_track(self, tr: _LMChatTrack, size: int, mtime: float, now: float) -> None:
        if size == tr.last_size and mtime <= tr.last_mtime and tr.updated_at > 0:
            return
        parsed = self._parse_conversation(tr.path, size)
        if not parsed:
            return
        tr.last_size = size
        tr.last_mtime = mtime

        if parsed["name"]:
            raw_title_full = str(parsed["name"])
            if self.privacy.is_sensitive_text(raw_title_full):
                tr.sensitive_prompt = True
            elif not tr.sensitive_prompt:
                tr.title = raw_title_full[:64]
        if parsed["model"]:
            tr.model = str(parsed["model"])[:64]
        tok_c = int(parsed["tokenCount"] or 0)
        if tok_c > 0:
            tr.context_tokens = tok_c

        user_ts = (int(parsed["user_ms"] or 0) / 1000.0) if parsed["user_ms"] else 0.0
        asst_ts = (int(parsed["asst_ms"] or 0) / 1000.0) if parsed["asst_ms"] else 0.0
        if user_ts > now + 5.0:
            user_ts = now
        if asst_ts > now + 5.0:
            asst_ts = now

        was_working = tr.zone in ("working", "briefing")
        is_new_prompt = user_ts > 0.0 and user_ts > (tr.user_ts + 0.25)
        tr.user_ts = max(tr.user_ts, user_ts)
        tr.asst_ts = max(tr.asst_ts, asst_ts)

        prompt_age = max(0.0, now - tr.user_ts) if tr.user_ts > 0.0 else float("inf")
        generating = bool(
            tr.user_ts > 0.0
            and (tr.asst_ts <= 0.0 or tr.user_ts > tr.asst_ts)
            and prompt_age <= self.idle_decay_seconds
        )
        if generating:
            if is_new_prompt or not was_working:
                tr.turn_started_at = tr.user_ts
                tr.last_user_input_at = tr.user_ts
                tr.turn_steps = 1
            else:
                tr.turn_steps += 1
            tr.zone = "briefing" if (now - tr.user_ts) < 1.8 else "working"
            tr.activity = "local_ai"
            tr.raw_detail = f"Running LM Studio ({tr.model})" if tr.model else "Running LM Studio"
            tr.updated_at = max(tr.updated_at, mtime, tr.user_ts)
        else:
            if was_working and tr.asst_ts >= tr.user_ts and tr.asst_ts > 0.0:
                tr.tasks_done += 1
            tr.zone = "ready"
            tr.activity = "idle"
            tr.raw_detail = "Finished & ready at hub"
            tr.updated_at = max(tr.updated_at, tr.asst_ts, mtime)

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        now = now if now is not None else time.time()
        discover_gap = 3.0 if self._tracks else 2.0
        if (now - self._last_discover) >= discover_gap or (now - self._last_discover) < -5.0:
            self._last_discover = now
            files = self._discover_files(now)
            seen = set()
            for fpath, mtime, size in files:
                stem = fpath.name.replace(".conversation.json", "")[:32]
                cid = f"lmchat-{stem}"
                seen.add(cid)
                tr = self._tracks.get(cid)
                if tr is None:
                    tr = _LMChatTrack(
                        crew_id=cid,
                        path=fpath,
                        color_index=_stable_color(cid),
                        updated_at=mtime,
                        turn_started_at=mtime,
                    )
                    self._tracks[cid] = tr
                self._refresh_track(tr, size, mtime, now)
            for cid in list(self._tracks.keys()):
                tr_c = self._tracks[cid]
                if not tr_c.path.exists() or (cid not in seen and (now - tr_c.updated_at) > self.lookback_seconds):
                    del self._tracks[cid]
        else:
            for cid, tr in list(self._tracks.items()):
                try:
                    st = tr.path.stat()
                except OSError:
                    del self._tracks[cid]
                    continue
                mt = min(st.st_mtime, now)
                if st.st_size != tr.last_size or mt > tr.last_mtime:
                    self._refresh_track(tr, st.st_size, mt, now)

        crews: List[CrewMember] = []
        for tr in sorted(self._tracks.values(), key=lambda x: x.updated_at, reverse=True):
            if tr.user_ts <= 0.0 and tr.asst_ts <= 0.0:
                continue
            gen_age = max(0.0, now - tr.user_ts) if tr.user_ts > 0.0 else max(0.0, now - tr.updated_at)
            zone = tr.zone
            activity = tr.activity
            raw_detail = tr.raw_detail
            if zone == "briefing" and (now - tr.last_user_input_at) >= 1.8:
                zone = "working"
                tr.zone = "working"
            if zone == "working" and gen_age > self.idle_decay_seconds:
                zone = "ready"
                activity = "idle"
                raw_detail = "Finished & ready at hub"
                tr.zone = "ready"
                tr.activity = "idle"
                tr.raw_detail = raw_detail

            raw_name = (
                "LM Studio"
                if (tr.sensitive_prompt and self.privacy.mode == "safe")
                else (f"LM · {tr.title}" if tr.title else (f"LM · {tr.model}" if tr.model else "LM Studio"))
            )
            safe_proj = self.privacy.sanitize_project("LM Studio")
            safe_name = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project="LM Studio",
                is_subagent=False,
                role="captain",
                expanded=False,
            )
            safe_full = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project="LM Studio",
                is_subagent=False,
                role="captain",
                expanded=True,
            )
            safe_detail = self.privacy.sanitize_detail(activity, raw_detail)
            crews.append(
                CrewMember(
                    id=tr.crew_id,
                    source=self.name,
                    name=safe_name,
                    full_name=safe_full,
                    project=safe_proj,
                    role="captain",
                    activity=activity,
                    zone=zone,
                    detail=safe_detail,
                    tool="lmstudio",
                    color_index=tr.color_index,
                    turn_steps=tr.turn_steps,
                    turn_started_at=tr.turn_started_at,
                    last_user_input_at=tr.last_user_input_at,
                    context_tokens=tr.context_tokens,
                    model=self.privacy.sanitize_model(tr.model),
                    tasks_done=tr.tasks_done,
                    updated_at=tr.updated_at,
                )
            )
        return crews[: self.max_sessions], []
