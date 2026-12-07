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
from pathlib import Path
from typing import Dict, List, Literal, Optional

from idlecrews.paths import get_config_dir

PrivacyMode = Literal["safe", "minimal", "full"]

# Built-in sensitive keyword buckets (EN + TH + JA + ZH + KO) -> safe neutral replacement label
SENSITIVE_BUCKETS: List[tuple[str, re.Pattern[str]]] = [
    (
        "Private",
        re.compile(
            r"(password|passwd|\bsecret\b|api[_\s-]?key|(?:api|auth|access|refresh|csrf|bearer|secret|session|discord)[_\s-]?token\b|\bbearer\b|credential|\botp\b|\bpin\b|private[_\s-]?key|\.env\b|\bid_rsa\b|seed\s?phrase|\bwallet\b|"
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
            r"(\bsalary\b|\bbank\b|\btax\b|\bdebt\b|\bloan\b|\bcredit\s?card\b|\bmortgage\b|\bpayroll\b|\binvoice\b|\bstock\b|\bdca\b|\bcrypto\b|\bportfolio\b|"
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
            r"(\bhospital\b|\bdoctor\b|\bmedical\b|\bmedical\s+diagnos|\bsymptom|\btherapy\b|\bdepress|\banxiety\b|\bmedication\b|"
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
            r"(relationship|girlfriend|boyfriend|breakup|family\s?issue|icloud|"
            r"แฟน|ความรัก|เลิกกัน|ครอบครัว|ชีวิตส่วนตัว|ระบาย|ท้อ|เหนื่อยใจ|"
            r"恋人|彼氏|彼女|別れ|家族問題|プライベート|"
            r"恋爱|分手|家庭矛盾|私人日记|情感|"
            r"연애|이별|가족문제|개인일기|사생활)",
            re.IGNORECASE,
        ),
    ),
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(
    r"(?:https?|postgres(?:ql)?|mongodb(?:\+srv)?|mysql|redis|amqp|ftp|sftp)://\S+|www\.\S+",
    re.IGNORECASE,
)
IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?::\d{1,5})?\b")
HOST_PORT_RE = re.compile(r"\b(?:localhost|(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}):\d{2,5}\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{2,3}[\s.-])\d{3,4}[\s.-]\d{3,4}\b")
LONG_NUM_RE = re.compile(r"\b\d{6,}\b")
# Cross-platform filesystem path redactor:
# - Windows drive paths (incl. spaces & extensions), Windows UNC paths, ~\ home paths
# - macOS / Linux paths (incl. spaces & extensions, ~/ home paths)
WIN_PATH_RE = re.compile(
    r"[A-Za-z]:[\\/](?:[^\\/\r\n\"'<>|?*]+[\\/])+[^\\/\r\n\"'<>|?*]+\.[A-Za-z0-9]{1,8}"
    r"|[A-Za-z]:[\\/]Users[\\/][^\s\\/\r\n\"'<>|?*]+(?:\s+[A-Z][^\s\\/\r\n\"'<>|?*]+)?(?:[\\/][^\s\"'<>|?*]+)*"
    r"|[A-Za-z]:[\\/](?:[^\\/\r\n\"'<>|?*]+[\\/])+[^\s\"'<>|?*]+"
    r"|[A-Za-z]:[\\/][^\s\"'<>|?*]+"
    r"|\\\\[^\s\\\"'<>|?*]+\\[^\s\\\"'<>|?*]+(?:\\[^\s\\\"'<>|?*]+)*"
    r"|~[\\/][^\s\"'<>|?*]+"
    r"|/(?:Users|home|Volumes|private|Library|var|etc|opt|tmp|mnt|srv)(?:/[^/\r\n\"'<>|?*]+)+/[^/\r\n\"'<>|?*]+\.[A-Za-z0-9]{1,8}"
    r"|/(?:Users|home)/[^\s/\r\n\"'<>|?*]+(?:\s+[^\s/\r\n\"'<>|?*]+)?(?:/[^\s\"'<>|?*]+)*"
    r"|/(?:Users|home|Volumes|private|Library|var|etc|opt|tmp|mnt|srv)(?:/[^/\r\n\"'<>|?*]+)+/[^\s\"'<>|?*]+"
    r"|/(?:Users|home|Volumes|private|Library|var|etc|opt|tmp|mnt|srv)/[^\s\"'<>|?*]+"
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
    r"Local (?:LLM|model) loaded(?:\s*\([^)]+\))?|"
    r"Local GPU standby|"
    r"GPU rendering(?:\s*\([^)]+\))?|"
    r"GPU \d+ active(?:\s*\([^)]+\))?|"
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
        self._mtime: float = -1.0
        self._last_reload_mono: float = -10.0
        self._cfg: dict = dict(DEFAULT_PRIVACY_CONFIG)
        self._extra_re: Optional[re.Pattern[str]] = None
        self._session_slots: Dict[str, int] = {}
        self._project_slots: Dict[str, str] = {}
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
            if not force and st.st_mtime == self._mtime:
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
                    words = [re.escape(str(w).strip()) for w in raw_words if str(w).strip()]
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
                self._mtime = st.st_mtime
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
            self._cfg["mode"] = mode
            self._save()

    def set_session_alias(self, session_id: str, alias: str) -> None:
        sid = str(session_id or "").strip()[:128]
        if not sid:
            return
        with self._lock:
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
            self._mtime = self.config_path.stat().st_mtime
            self._last_reload_mono = time.monotonic()
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _slot_for_session(self, session_id: str) -> int:
        if session_id not in self._session_slots:
            self._session_slots[session_id] = len(self._session_slots) + 1
        return self._session_slots[session_id]

    def _slot_for_project(self, project: str) -> str:
        if project not in self._project_slots:
            idx = len(self._project_slots)
            letter = chr(ord("A") + (idx % 26))
            self._project_slots[project] = f"Project {letter}"
        return self._project_slots[project]

    def _match_sensitive_bucket(self, text: str) -> Optional[str]:
        if not text:
            return None
        if self._extra_re and self._extra_re.search(text):
            return "Private"
        for label, pat in SENSITIVE_BUCKETS:
            if pat.search(text):
                return label
        if EMAIL_RE.search(text) or HEX_SECRET_RE.search(text) or API_SECRET_RE.search(text):
            return "Private"
        return None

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
        s = URL_RE.sub("", text)
        s = EMAIL_RE.sub("", s)
        s = WIN_PATH_RE.sub("", s)
        s = IPV4_RE.sub("", s)
        s = HOST_PORT_RE.sub("", s)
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

            slot = self._slot_for_session(session_id)

            if is_subagent:
                role_names = {
                    "browser": "Browser",
                    "research": "Research",
                    "artist": "Artist",
                    "image-generator": "Artist",
                    "self": "Clone",
                    "clone": "Clone",
                    "gpu": "GPU Worker",
                }
                if self.mode != "minimal" and role.lower() not in role_names:
                    sub_raw = " ".join(str(raw_title or "").strip().split())
                    if sub_raw and not (self.mode == "safe" and self._match_sensitive_bucket(sub_raw)):
                        sub_clean = self._strip_sensitive_tokens(sub_raw)
                        sub_clean = " ".join(sub_clean.split())
                        if sub_clean and (self.mode == "full" or len(sub_clean) <= 32):
                            lim = 36 if expanded else 16
                            return self._thai_safe_trim(sub_clean, lim) if len(sub_clean) > lim else sub_clean
                return role_names.get(role.lower(), f"Sub #{slot}")

            if self.mode == "minimal":
                return f"Crew #{slot}"

            # 2. Check raw prompt/title for any sensitive topic/pattern (0 AI tokens!)
            text = " ".join(str(raw_title or "").strip().split())
            if self.mode == "safe":
                bucket = self._match_sensitive_bucket(text)
                if bucket:
                    return f"{bucket} #{slot}"

            # Strip URLs, paths, emails, IPs, host:port, phones, API keys, hex secrets, long numbers before shortening
            cleaned = URL_RE.sub("", text)
            cleaned = EMAIL_RE.sub("", cleaned)
            cleaned = WIN_PATH_RE.sub("", cleaned)
            cleaned = IPV4_RE.sub("", cleaned)
            cleaned = HOST_PORT_RE.sub("", cleaned)
            cleaned = PHONE_RE.sub("", cleaned)
            cleaned = API_SECRET_RE.sub("", cleaned)
            cleaned = HEX_SECRET_RE.sub("", cleaned)
            cleaned = LONG_NUM_RE.sub("", cleaned)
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

    @classmethod
    def _thai_safe_trim(cls, text: str, max_len: int) -> str:
        """Trim text without splitting Thai combining clusters, dropping า/ำ, or leaving orphan เ/แ/โ/ใ/ไ."""
        if len(text) <= max_len:
            return text
        end = max(1, max_len - 1)
        # Only roll back a Thai cluster if the dropped character at `end` is a combining mark!
        if end < len(text) and cls._is_thai_comb(text[end]):
            while end > 0 and cls._is_thai_comb(text[end - 1]):
                end -= 1
            if end > 0:
                end -= 1
        cut = text[:end]
        # Strip trailing punctuation connectors & dangling Thai leading vowels (เ แ โ ใ ไ) — NEVER า/ำ or complete tone marks!
        while cut and (cut[-1] in " &-·:/,|(.…" or ("\u0e40" <= cut[-1] <= "\u0e44")):
            cut = cut[:-1]
        if not cut:
            cut = text[: max(1, max_len - 1)].rstrip()
        return cut + "…"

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
                    return self._thai_safe_trim(raw_detail.strip(), 32)
                if raw_detail and _SAFE_DETAIL_PASSTHROUGH_RE.match(raw_detail.strip()):
                    return raw_detail.strip()
                return SAFE_ACTIVITY_DETAILS.get(activity, "Working")
            # Full mode: still strip secrets/emails/URLs/paths/IPs/phones
            cleaned = raw_detail
            cleaned = API_SECRET_RE.sub("[key]", cleaned)
            cleaned = HEX_SECRET_RE.sub("[key]", cleaned)
            cleaned = URL_RE.sub("[url]", cleaned)
            cleaned = EMAIL_RE.sub("[redacted]", cleaned)
            cleaned = IPV4_RE.sub("[ip]", cleaned)
            cleaned = HOST_PORT_RE.sub("[host]", cleaned)
            cleaned = PHONE_RE.sub("[redacted]", cleaned)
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
