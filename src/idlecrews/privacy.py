"""Zero-token 100% local privacy filter and label shortener for IdleCrews.

Safe by default without needing a separate streamer mode:
- Never calls any AI/LLM (0 extra tokens, <0.1 ms local rules)
- Automatically replaces sensitive topics (finance, tax, medical, credentials,
  relationships, personal IDs/numbers/emails/URLs) with clean generic labels
- Supports customizable aliases and per-session manual renaming via config/privacy.json
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple

from idlecrews.paths import get_config_dir

PrivacyMode = Literal["safe", "minimal", "full"]

# Built-in sensitive keyword buckets (EN + TH + JA + ZH + KO) -> safe neutral replacement label
SENSITIVE_BUCKETS: List[tuple[str, re.Pattern[str]]] = [
    (
        "Private",
        re.compile(
            r"(passwords?|passwd|\bsecrets?\b|api[_\s-]?keys?|(?:api|auth|access|refresh|csrf|bearer|secret|session|discord)[_\s-]?tokens?\b|\bbearer\b|credentials?|\botp\b|\bpin\b|\bssn\b|social\s+security|confidential|\bnda\b|private[_\s-]?keys?|\.env\b|\bid_rsa\b|seed\s?phrase|\bwallets?\b|"
            r"รหัสผ่าน|บัตรประชาชน|เลขบัญชี|พาสเวิร์ด|ส่วนตัว|ความลับ|"
            r"パスワード|秘密鍵|暗証番号|個人情報|"
            r"密码|密钥|私密|身份证|银行卡号|"
            r"비밀번호|개인키|주민등록|비공개)",
            re.IGNORECASE,
        ),
    ),
    (
        "Finance",
        re.compile(
            r"(\bfinances?\b|\bfinancial\b|\bsalary\b|\bsalaries\b|\bbanks?\b|\btax(?:es|ation)?\b|\bdebts?\b|\bloans?\b|\bcredit\s?cards?\b|\bmortgages?\b|\bpayroll\b|\binvoices?\b|\bstocks?\b|\bdca\b|\bcrypto\b|\bportfolios?\b|"
            r"เงินเดือน|ภาษี|ธนาคาร|หนี้สิน|กู้เงิน|สินเชื่อ|บัตรเครดิต|ประกันสังคม|สรรพากร|ลงทุน|หุ้น|พอร์ต|รายรับ|รายจ่าย|ค่าใช้จ่าย|"
            r"給与|給料|銀行|税金|確定申告|ローン|クレカ|投資|株式|"
            r"工资|薪资|银行|税务|贷款|信用卡|账单|股票|理财|投资|"
            r"급여|월급|은행|세금|대출|신용카드|주식|투자|계좌)",
            re.IGNORECASE,
        ),
    ),
    (
        "Health",
        re.compile(
            r"(\bhospitals?\b|\bdoctors?\b|\bmedical\b|\bmedical\s+diagnos|\bsymptoms?|\btherapy\b|\bdepress|\banxiety\b|\bmedications?\b|"
            r"โรงพยาบาล|หาหมอ|คุณหมอ|แพทย์|ป่วย|อาการป่วย|กินยา|ทานยา|จ่ายยา|สุขภาพจิต|ซึมเศร้า|เครียดมาก|"
            r"病院|医者|診療|診断|通院|処方|うつ|メンタル|"
            r"医院|看病|医生|体检|抑郁|焦虑|处方药|"
            r"병원|의사|진료|처방|우울|불안|건강검진)",
            re.IGNORECASE,
        ),
    ),
    (
        "Personal",
        re.compile(
            r"(relationships?|girlfriends?|boyfriends?|breakups?|family\s?issues?|resignations?|icloud|"
            r"แฟน|ความรัก|เลิกกัน|ครอบครัว|ชีวิตส่วนตัว|ระบาย|ท้อ|เหนื่อยใจ|"
            r"恋人|彼氏|彼女|別れ|家族問題|プライベート|"
            r"恋爱|分手|家庭矛盾|私人日记|情感|"
            r"연애|이별|가족문제|개인일기|사생활)",
            re.IGNORECASE,
        ),
    ),
]

_CAMEL_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
URL_RE = re.compile(
    r"(?:https?|wss?|file|s3|gs|ssh|postgres(?:ql)?|mongodb(?:\+srv)?|mysql|redis|amqp|ftp|sftp)://\S+|www\.\S+",
    re.IGNORECASE,
)
IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?::\d{1,5})?\b")
HOST_PORT_RE = re.compile(r"(?<![A-Za-z0-9.-])(?:localhost|(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}):\d{2,5}\b", re.IGNORECASE)
MODEL_HOST_PORT_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:localhost|[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]+)*):\d{2,5}\b",
    re.IGNORECASE,
)
CARD_RE = re.compile(r"\b(?:\d{4}[\s-]){3}\d{4}\b")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
THAI_ID_RE = re.compile(r"\b\d-\d{4}-\d{5}-\d{2}-\d\b")
PHONE_RE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{2,3}[\s.-])\d{3,4}[\s.-]\d{3,4}\b")
LONG_NUM_RE = re.compile(r"\b\d{6,}\b")
MODEL_LONG_NUM_RE = re.compile(r"\b\d{9,}\b")
# Cross-platform filesystem path redactor:
# - Windows drive paths (incl. spaces & extensions), Windows UNC paths, ~\ home paths
# - macOS / Linux paths (incl. spaces & extensions, ~/ home paths)
WIN_PATH_RE = re.compile(
    r"[A-Za-z]:[\\/](?:[^\\/\r\n\"'<>|?*]+[\\/])+[^\\/\r\n\"'<>|?*]+\.[A-Za-z0-9]{1,8}"
    r"|[A-Za-z]:[\\/][Uu][Ss][Ee][Rr][Ss][\\/][^\s\\/\r\n\"'<>|?*]+(?:\s+[^\s\\/\r\n\"'<>|?*]+){0,3}(?:[\\/][^\s\"'<>|?*]+)*"
    r"|[A-Za-z]:[\\/](?:[^\\/\r\n\"'<>|?*]+[\\/])+[^\s\"'<>|?*]+"
    r"|[A-Za-z]:[\\/][^\s\"'<>|?*]+"
    r"|\\\\[^\s\\\"'<>|?*]+\\[^\s\\\"'<>|?*]+(?:\\[^\s\\\"'<>|?*]+)*"
    r"|~[\\/][^\s\"'<>|?*]+"
    r"|/Applications/[^/\r\n\"'<>|?*]+\.app(?:/[^\s\"'<>|?*]*)?"
    r"|/(?:Users|home|root|Volumes|private|Library|Applications|var|etc|opt|tmp|mnt|srv)(?:/[^/\r\n\"'<>|?*]+)+/[^/\r\n\"'<>|?*]+\.[A-Za-z0-9]{1,8}"
    r"|/(?:Users|home|root)/[^\s/\r\n\"'<>|?*]+(?:\s+[^\s/\r\n\"'<>|?*]+){0,3}(?:/[^\s\"'<>|?*]+)*"
    r"|/(?:Users|home|root|Volumes|private|Library|Applications|var|etc|opt|tmp|mnt|srv)(?:/[^/\r\n\"'<>|?*]+)+/[^\s\"'<>|?*]+"
    r"|/(?:Users|home|root|Volumes|private|Library|var|etc|opt|tmp|mnt|srv)/[^\s\"'<>|?*]+"
)
HEX_SECRET_RE = re.compile(r"\b[0-9a-fA-F]{20,}\b")
API_SECRET_RE = re.compile(
    r"\b(?:sk-(?:proj|ant|live|test)-[A-Za-z0-9_-]{12,}|sk-[A-Za-z0-9]{20,}|"
    r"(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{16,}|"
    r"stripe_(?:live|test)_[A-Za-z0-9]{16,}|"
    r"gh[pous]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|"
    r"hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{25,}|"
    r"xox[bpas]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}(?:\.[A-Za-z0-9_-]+)?)\b"
)
# Strictly zero-PII system status phrases safe to pass through in Privacy: Safe mode for accurate i18n bubbles
_SAFE_DETAIL_PASSTHROUGH_RE = re.compile(
    r"^(?:"
    r"Hit error · check chat|"
    r"Stream hiccup · retrying|"
    r"Waiting for your choice|"
    r"Waiting for background task|"
    r"Waiting for peer repl(?:y|ies)|"
    r"Waiting on \d+ subagent(?:\(s\)|s)?|"
    r"Updating plan \(\d+/\d+\)|"
    r"Local (?:LLM|model) loaded(?:\s*\((?:\d+(?:\.\d+)?\s*(?:GB|MB)(?:\s*VRAM)?|\d+)\))?|"
    r"Local GPU standby|"
    r"GPU rendering(?:\s*\((?:\d+(?:\s*jobs?)?|\d+/\d+|\d+%|\+\d+\s*q)\))?|"
    r"GPU \d+ active(?:\s*\((?:\d+(?:\s*jobs?)?|\d+/\d+|\d+%|\+\d+\s*q)\))?|"
    r"Local GPU job done|"
    r"Huddling face-to-face"
    r")$"
)

DEFAULT_PRIVACY_CONFIG = {
    "mode": "safe",  # "safe" (auto-filter sensitive) | "minimal" (Crew #1 / Project A only) | "full"
    "max_label_len": 18,
    "project_aliases": {},
    "session_aliases": {},
    "extra_sensitive_words": [],
}

SAFE_ACTIVITY_DETAILS: Dict[str, str] = {
    "coding": "Editing code",
    "terminal": "Running command",
    "local_ai": "Running Local GPU AI",
    "generating": "Generating media",
    "web": "Searching web",
    "reading": "Reading docs",
    "visual_qa": "Visual QA",
    "planning": "Updating plan",
    "thinking": "Synthesizing",
    "commanding": "Coordinating subagent",
    "communicating": "Consulting peer",
    "waiting": "Waiting for input",
    "idle": "Ready at hub",
}


class PrivacyFilter:
    """Deterministic local privacy sanitizer with hot-reloaded config/privacy.json."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self.config_path = config_path or (get_config_dir() / "privacy.json")
        self._lock = threading.RLock()
        self._mtime: Tuple[int, int] = (0, -1)
        self._last_reload_mono: float = -10.0
        self._cfg: dict = dict(DEFAULT_PRIVACY_CONFIG)
        self._extra_re: Optional[re.Pattern[str]] = None
        self._session_slots: Dict[str, int] = {}
        self._subagent_slots: Dict[str, int] = {}
        self._pulse_slots: Dict[str, int] = {}
        self._local_slots: Dict[str, int] = {}
        self._ref_slots: Dict[str, int] = {}
        self._project_slots: Dict[str, str] = {}
        self._next_session_slot: int = 1
        self._next_subagent_slot: int = 1
        self._next_pulse_slot: int = 1
        self._next_local_slot: int = 1
        self._next_ref_slot: int = 1
        self._next_project_slot: int = 0
        self._ensure_config()
        self.reload_if_changed(force=True)

    def _ensure_config(self) -> None:
        try:
            if not self.config_path.exists():
                self._save()
        except OSError:
            pass

    def reload_if_changed(self, force: bool = False) -> None:
        with self._lock:
            mono = time.monotonic()
            if not force and (mono - self._last_reload_mono) < 2.0:
                return
            self._last_reload_mono = mono
            try:
                st = self.config_path.stat()
            except OSError:
                return
            sig = (st.st_mtime_ns, st.st_size)
            if not force and sig == self._mtime:
                return
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if not isinstance(raw, dict):
                    return
                merged = dict(DEFAULT_PRIVACY_CONFIG)
                merged.update(raw)
                if not isinstance(merged.get("project_aliases"), dict):
                    merged["project_aliases"] = {}
                if not isinstance(merged.get("session_aliases"), dict):
                    merged["session_aliases"] = {}
                raw_words = merged.get("extra_sensitive_words")
                if isinstance(raw_words, (list, tuple)):
                    words = [re.escape(w.strip()) for w in raw_words if isinstance(w, str) and w.strip()]
                else:
                    words = []
                    merged["extra_sensitive_words"] = []
                try:
                    ml = int(float(merged.get("max_label_len") or 18))
                    merged["max_label_len"] = max(12, min(20, ml))
                except (TypeError, ValueError, OverflowError):
                    merged["max_label_len"] = 18
                self._cfg = merged
                self._extra_re = re.compile("|".join(words), re.IGNORECASE) if words else None
                self._mtime = sig
            except Exception:
                pass

    @property
    def mode(self) -> PrivacyMode:
        with self._lock:
            m = str(self._cfg.get("mode") or "safe")
            return m if m in ("safe", "minimal", "full") else "safe"  # type: ignore[return-value]

    def set_mode(self, mode: PrivacyMode) -> None:
        if mode not in ("safe", "minimal", "full"):
            return
        with self._lock:
            self.reload_if_changed(force=True)
            self._cfg["mode"] = mode
            self._save()

    def set_session_alias(self, session_id: str, alias: str) -> None:
        sid = str(session_id or "").strip()[:128]
        if not sid:
            return
        with self._lock:
            self.reload_if_changed(force=True)
            raw_aliases = self._cfg.get("session_aliases")
            aliases = dict(raw_aliases) if isinstance(raw_aliases, dict) else {}
            clean_raw = " ".join(alias.strip().split())
            clean = self._thai_safe_trim(clean_raw, 20) if len(clean_raw) > 20 else clean_raw
            if clean:
                aliases.pop(sid, None)
                aliases[sid] = clean
                # Cap stored alias count so repeated renames never bloat config/privacy.json unboundedly
                while len(aliases) > 500:
                    aliases.pop(next(iter(aliases)), None)
            else:
                aliases.pop(sid, None)
            self._cfg["session_aliases"] = aliases
            self._save()

    def _save(self) -> None:
        tmp_path: Optional[Path] = None
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_str = tempfile.mkstemp(
                dir=str(self.config_path.parent),
                prefix=f".{self.config_path.name}.",
                suffix=".tmp",
            )
            tmp_path = Path(tmp_str)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(self._cfg, indent=2, ensure_ascii=False) + "\n")
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            for attempt in range(3):
                try:
                    os.replace(tmp_path, self.config_path)
                    tmp_path = None
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.03)
            st = self.config_path.stat()
            self._mtime = (st.st_mtime_ns, st.st_size)
            self._last_reload_mono = time.monotonic()
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _lru_slot(store: Dict[str, int], next_val: int, key: str, max_entries: int = 2000) -> Tuple[int, int]:
        if key in store:
            val = store.pop(key)
            store[key] = val
            return val, next_val
        val = next_val
        store[key] = val
        while len(store) > max_entries:
            store.pop(next(iter(store)), None)
        return val, next_val + 1

    def _evict_captain_slot(self, session_id: str) -> None:
        """Remove a reclassified subagent/local station from Captain slots and reclaim unoccupied tip slots."""
        with self._lock:
            popped = self._session_slots.pop(session_id, None)
            if popped is not None and len(self._session_slots) < 2000:
                max_live = max(self._session_slots.values(), default=0)
                if self._next_session_slot > max_live + 1:
                    self._next_session_slot = max_live + 1

    def _slot_for_session(self, session_id: str) -> int:
        """Captain-only slot allocator (isolated from ephemeral subagents, pulses, local stations, and unmapped refs)."""
        with self._lock:
            self._subagent_slots.pop(session_id, None)
            self._local_slots.pop(session_id, None)
            self._ref_slots.pop(session_id, None)
            val, self._next_session_slot = self._lru_slot(
                self._session_slots, self._next_session_slot, session_id, max_entries=2000
            )
            return val

    def _slot_for_subagent(self, session_id: str) -> int:
        """Subagent-only slot allocator (never consumes or evicts Captain slots)."""
        with self._lock:
            self._evict_captain_slot(session_id)
            self._local_slots.pop(session_id, None)
            self._ref_slots.pop(session_id, None)
            val, self._next_subagent_slot = self._lru_slot(
                self._subagent_slots, self._next_subagent_slot, session_id, max_entries=2000
            )
            return val

    def _slot_for_pulse(self, pulse_id: str) -> int:
        """Ephemeral pulse ID allocator (never consumes or evicts Captain/Subagent slots)."""
        with self._lock:
            val, self._next_pulse_slot = self._lru_slot(
                self._pulse_slots, self._next_pulse_slot, pulse_id, max_entries=2000
            )
            return val

    def _slot_for_local(self, station_id: str) -> int:
        """Local AI pedestal slot allocator (isolated from walking Captains and ephemeral items)."""
        with self._lock:
            self._evict_captain_slot(station_id)
            self._subagent_slots.pop(station_id, None)
            self._ref_slots.pop(station_id, None)
            val, self._next_local_slot = self._lru_slot(
                self._local_slots, self._next_local_slot, station_id, max_entries=128
            )
            return val

    def _slot_for_ref(self, ref_id: str) -> int:
        """Unmapped/dangling external reference allocator (never pollutes Captain or Subagent slots)."""
        with self._lock:
            val, self._next_ref_slot = self._lru_slot(
                self._ref_slots, self._next_ref_slot, ref_id, max_entries=2000
            )
            return val

    def _slot_for_project(self, project: str) -> str:
        if project in self._project_slots:
            val = self._project_slots.pop(project)
            self._project_slots[project] = val
            return val
        idx = self._next_project_slot
        self._next_project_slot += 1
        label = f"Project {chr(ord('A') + idx)}" if idx < 26 else f"Project {idx + 1}"
        self._project_slots[project] = label
        while len(self._project_slots) > 1000:
            self._project_slots.pop(next(iter(self._project_slots)), None)
        return label

    def _match_sensitive_bucket(self, text: str) -> Optional[str]:
        if not text:
            return None
        bounded = text[:4096]
        norm = _CAMEL_SPLIT_RE.sub(r"\1 \2", bounded).replace("_", " ").replace("-", " ")
        if self._extra_re and (self._extra_re.search(bounded) or self._extra_re.search(norm)):
            return "Private"
        for label, pat in SENSITIVE_BUCKETS:
            if pat.search(bounded) or pat.search(norm):
                return label
        if (
            ("@" in bounded and EMAIL_RE.search(bounded))
            or CARD_RE.search(bounded)
            or SSN_RE.search(bounded)
            or THAI_ID_RE.search(bounded)
            or HEX_SECRET_RE.search(bounded)
            or API_SECRET_RE.search(bounded)
        ):
            return "Private"
        return None

    def is_sensitive_text(self, text: str) -> bool:
        """Check full text (up to 4096 chars) for sensitive buckets/PII before adapters truncate titles."""
        if not text:
            return False
        with self._lock:
            self.reload_if_changed()
            return self._match_sensitive_bucket(text) is not None

    def sanitize_project(self, raw_project: str) -> str:
        with self._lock:
            self.reload_if_changed()
            raw = raw_project.strip()
            if not raw:
                return ""
            if self.mode == "minimal":
                return self._slot_for_project(raw)

            raw_aliases = self._cfg.get("project_aliases")
            aliases: Dict[str, str] = raw_aliases if isinstance(raw_aliases, dict) else {}
            for k, v in aliases.items():
                if str(k).lower() == raw.lower():
                    sv = str(v)
                    return self._thai_safe_trim(sv, 14) if len(sv) > 14 else sv

            if self.mode == "safe":
                bucket = self._match_sensitive_bucket(raw)
                if bucket:
                    return bucket
            cleaned = self._strip_sensitive_tokens(raw)
            cleaned = " ".join(cleaned.split())
            if not cleaned:
                return self._slot_for_project(raw)
            return self._thai_safe_trim(cleaned, 14) if len(cleaned) > 14 else cleaned

    @staticmethod
    def _strip_sensitive_tokens(text: str) -> str:
        s = text[:4096]
        s = URL_RE.sub("", s)
        if "@" in s:
            s = EMAIL_RE.sub("", s)
        s = WIN_PATH_RE.sub("", s)
        s = IPV4_RE.sub("", s)
        if ":" in s:
            s = HOST_PORT_RE.sub("", s)
        s = CARD_RE.sub("", s)
        s = SSN_RE.sub("", s)
        s = THAI_ID_RE.sub("", s)
        s = PHONE_RE.sub("", s)
        s = API_SECRET_RE.sub("", s)
        s = HEX_SECRET_RE.sub("", s)
        s = LONG_NUM_RE.sub("", s)
        return s

    def sanitize_session_name(
        self,
        session_id: str,
        raw_title: str,
        project: str = "",
        is_subagent: bool = False,
        role: str = "captain",
        expanded: bool = False,
        is_local_station: bool = False,
    ) -> str:
        with self._lock:
            self.reload_if_changed()
            # 1. Explicit user alias always wins (unless minimal mode)
            raw_aliases = self._cfg.get("session_aliases")
            aliases: Dict[str, str] = raw_aliases if isinstance(raw_aliases, dict) else {}
            if self.mode != "minimal" and session_id in aliases:
                val = str(aliases[session_id])
                lim = 42 if expanded else 18
                return self._thai_safe_trim(val, lim) if len(val) > lim else val

            if is_subagent:
                # Reclassify cleanly even on early return (e.g. Tick-1 DB lag race before role='research' hydrated)
                self._evict_captain_slot(session_id)
                self._local_slots.pop(session_id, None)
                self._ref_slots.pop(session_id, None)
                role_low = str(role or "").strip().lower()
                role_names = {
                    "browser": "Browser",
                    "research": "Research",
                    "artist": "Artist",
                    "image-generator": "Artist",
                    "self": "Clone",
                    "clone": "Clone",
                    "gpu": "GPU Worker",
                }
                if self.mode != "minimal" and role_low not in role_names:
                    proj_sensitive = bool(self.mode == "safe" and project and self._match_sensitive_bucket(project))
                    sub_raw = " ".join(str(raw_title or "").strip().split())
                    if sub_raw and not proj_sensitive and not (self.mode == "safe" and self._match_sensitive_bucket(sub_raw)):
                        sub_clean = self._strip_sensitive_tokens(sub_raw)
                        sub_clean = " ".join(sub_clean.split())
                        if sub_clean and (self.mode == "full" or len(sub_clean) <= 32):
                            lim = 36 if expanded else 16
                            return self._thai_safe_trim(sub_clean, lim) if len(sub_clean) > lim else sub_clean
                role_label = role_names.get(role_low)
                if role_label is not None:
                    return role_label
                return f"Sub #{self._slot_for_subagent(session_id)}"

            if is_local_station:
                self._evict_captain_slot(session_id)
                self._subagent_slots.pop(session_id, None)
                self._ref_slots.pop(session_id, None)
                if self.mode == "minimal":
                    return "Local AI"
                text = " ".join(str(raw_title or "").strip()[:4096].split())
                if self.mode == "safe" and self._match_sensitive_bucket(text):
                    return "Local AI"
                cleaned = self._strip_sensitive_tokens(text)
                cleaned = re.sub(r"[<>`\"'{}[\]]+", " ", cleaned)
                cleaned = " ".join(cleaned.split())
                if not cleaned:
                    return "Local AI"
                if expanded:
                    max_len = 44
                else:
                    try:
                        max_len = min(20, max(12, int(float(self._cfg.get("max_label_len") or 18))))
                    except (TypeError, ValueError, OverflowError):
                        max_len = 18
                if self.mode == "safe":
                    safe_proj = self.sanitize_project(project)
                    if safe_proj and safe_proj in ("Personal", "Private", "Finance", "Health"):
                        return "Local AI"
                    if len(cleaned) > 54:
                        return "Local AI"
                return cleaned if len(cleaned) <= max_len else self._thai_safe_trim(cleaned, max_len)

            slot = self._slot_for_session(session_id)

            if self.mode == "minimal":
                return f"Crew #{slot}"

            # 2. Check raw prompt/title for any sensitive topic/pattern (0 AI tokens!)
            text = " ".join(str(raw_title or "").strip()[:4096].split())
            if self.mode == "safe":
                bucket = self._match_sensitive_bucket(text)
                if bucket:
                    return f"{bucket} #{slot}"

            # Strip URLs, paths, emails, IPs, host:port, cards, IDs, phones, API keys, hex secrets, long numbers before shortening
            cleaned = self._strip_sensitive_tokens(text)
            cleaned = re.sub(r"[<>`\"'{}[\]]+", " ", cleaned)
            cleaned = " ".join(cleaned.split())

            if expanded:
                max_len = 44
            else:
                # Show natural concise titles (~18 chars: 'API Refactor', 'Model Training', 'Docs Cleanup')
                try:
                    max_len = min(20, max(12, int(float(self._cfg.get("max_label_len") or 18))))
                except (TypeError, ValueError, OverflowError):
                    max_len = 18

            # In safe mode, avoid leaking sensitive categories or long raw conversational sentences
            if self.mode == "safe":
                safe_proj = self.sanitize_project(project)
                if safe_proj and safe_proj in ("Personal", "Private", "Finance", "Health"):
                    return f"{safe_proj} #{slot}"
                if len(cleaned) > 54 or not cleaned:
                    return f"{safe_proj} #{slot}" if safe_proj else f"Session #{slot}"

            if not cleaned:
                safe_proj = self.sanitize_project(project)
                return f"{safe_proj} #{slot}" if safe_proj else f"Session #{slot}"

            if len(cleaned) <= max_len:
                return cleaned
            return self._thai_safe_trim(cleaned, max_len)

    @staticmethod
    def _is_thai_comb(ch: str) -> bool:
        return ch in ("\u0e31", "\u0e33") or ("\u0e34" <= ch <= "\u0e3a") or ("\u0e47" <= ch <= "\u0e4e")

    @staticmethod
    def _is_cluster_extender(ch: str) -> bool:
        if ch in ("\u200d", "\ufe0e", "\ufe0f", "\u0e31", "\u0e33"):
            return True
        if ("\u0e34" <= ch <= "\u0e3a") or ("\u0e47" <= ch <= "\u0e4e"):
            return True
        if "\U0001f3fb" <= ch <= "\U0001f3ff":
            return True
        return unicodedata.category(ch) in ("Mn", "Mc", "Me")

    @classmethod
    def _thai_safe_trim(cls, text: str, max_len: int) -> str:
        """Trim text without splitting Unicode grapheme clusters (Thai, NFD accents, ZWJ/flag/skin-tone emoji)."""
        norm = unicodedata.normalize("NFC", text)
        if len(norm) <= max_len:
            return norm
        end = max(1, max_len - 1)
        while end > 0 and end < len(norm):
            dropped = norm[end]
            prev = norm[end - 1]
            if dropped == "\u0e32" and ("\u0e48" <= prev <= "\u0e4b"):
                end -= 1
                while end > 0 and cls._is_thai_comb(norm[end - 1]):
                    end -= 1
                if end > 0:
                    end -= 1
                continue
            if cls._is_cluster_extender(dropped) or prev == "\u200d":
                end -= 1
                while end > 0 and (cls._is_cluster_extender(norm[end - 1]) or norm[end - 1] == "\u200d"):
                    end -= 1
                if end > 0:
                    end -= 1
                continue
            break
        if end > 0 and ("\U0001f1e6" <= norm[end - 1] <= "\U0001f1ff"):
            ri_count = 0
            k = end - 1
            while k >= 0 and ("\U0001f1e6" <= norm[k] <= "\U0001f1ff"):
                ri_count += 1
                k -= 1
            if ri_count % 2 == 1:
                end -= 1
        cut = norm[:end]
        while cut and (cut[-1] in " &-·:/,|(.…\u200d" or ("\u0e40" <= cut[-1] <= "\u0e44")):
            cut = cut[:-1]
        if not cut:
            cut = norm[: max(1, max_len - 1)].rstrip()
        return cut + "…"

    def sanitize_model(self, raw_model: str) -> str:
        """Sanitize LLM/GPU model labels (hidden in minimal; secrets/sensitive buckets redacted in safe/full)."""
        with self._lock:
            self.reload_if_changed()
            if self.mode == "minimal":
                return ""
            cleaned = str(raw_model or "").strip()[:96]
            if not cleaned:
                return ""
            cleaned = API_SECRET_RE.sub("[key]", cleaned)
            cleaned = HEX_SECRET_RE.sub("[key]", cleaned)
            cleaned = URL_RE.sub("[url]", cleaned)
            if "@" in cleaned:
                cleaned = EMAIL_RE.sub("[redacted]", cleaned)
            cleaned = IPV4_RE.sub("[ip]", cleaned)
            if ":" in cleaned:
                cleaned = MODEL_HOST_PORT_RE.sub("[host]", cleaned)
            cleaned = CARD_RE.sub("[redacted]", cleaned)
            cleaned = SSN_RE.sub("[redacted]", cleaned)
            cleaned = THAI_ID_RE.sub("[redacted]", cleaned)
            cleaned = PHONE_RE.sub("[redacted]", cleaned)
            cleaned = MODEL_LONG_NUM_RE.sub("[redacted]", cleaned)
            cleaned = WIN_PATH_RE.sub("[path]", cleaned)
            if self.mode == "safe":
                if self._match_sensitive_bucket(cleaned):
                    return "Local Model"
            return " ".join(cleaned.split())[:64]

    def sanitize_detail(self, activity: str, raw_detail: str = "", allow_demo: bool = False) -> str:
        with self._lock:
            self.reload_if_changed()
            # In safe & minimal modes, NEVER display raw filenames, search queries, or CLI commands!
            if self.mode == "minimal":
                if activity == "waiting" and raw_detail in ("Hit error · check chat", "Stream hiccup · retrying"):
                    return raw_detail
                return SAFE_ACTIVITY_DETAILS.get(activity, "Working")
            if self.mode == "safe":
                if allow_demo and raw_detail and raw_detail.strip():
                    return self._thai_safe_trim(raw_detail.strip()[:256], 32)
                clean_safe_det = raw_detail.strip() if raw_detail else ""
                if clean_safe_det and len(clean_safe_det) <= 128 and _SAFE_DETAIL_PASSTHROUGH_RE.match(clean_safe_det):
                    return clean_safe_det
                return SAFE_ACTIVITY_DETAILS.get(activity, "Working")
            # Full mode: still strip secrets/emails/URLs/paths/IPs/cards/IDs/phones/long numbers
            cleaned = str(raw_detail or "")[:4096]
            cleaned = API_SECRET_RE.sub("[key]", cleaned)
            cleaned = HEX_SECRET_RE.sub("[key]", cleaned)
            cleaned = URL_RE.sub("[url]", cleaned)
            if "@" in cleaned:
                cleaned = EMAIL_RE.sub("[redacted]", cleaned)
            cleaned = IPV4_RE.sub("[ip]", cleaned)
            if ":" in cleaned:
                cleaned = MODEL_HOST_PORT_RE.sub("[host]", cleaned)
            cleaned = CARD_RE.sub("[redacted]", cleaned)
            cleaned = SSN_RE.sub("[redacted]", cleaned)
            cleaned = THAI_ID_RE.sub("[redacted]", cleaned)
            cleaned = PHONE_RE.sub("[redacted]", cleaned)
            cleaned = LONG_NUM_RE.sub("[redacted]", cleaned)
            cleaned = WIN_PATH_RE.sub("[path]", cleaned)
            cleaned = " ".join(cleaned.split())
            return self._thai_safe_trim(cleaned, 32) if cleaned else SAFE_ACTIVITY_DETAILS.get(activity, "Working")

    def to_public_dict(self) -> dict:
        with self._lock:
            cur_mode = self.mode
            return {
                "mode": cur_mode,
                "config_path": str(self.config_path) if cur_mode == "full" else "config/privacy.json",
                "ai_tokens_used_for_filter": 0,
            }
