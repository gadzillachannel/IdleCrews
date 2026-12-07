"""Zero-token local internationalization (i18n) for IdleCrews desktop tray, dialogs, and API.

Supports: Auto-detect OS locale + English (en), Thai (th), Japanese (ja), Chinese Simplified (zh), Korean (ko).
"""

from __future__ import annotations

import ctypes
import locale
import os
import subprocess
import sys
from typing import Dict, Optional, Tuple

SUPPORTED_LANGS: Tuple[str, ...] = ("auto", "en", "th", "ja", "zh", "ko")
CONCRETE_LANGS: Tuple[str, ...] = ("en", "th", "ja", "zh", "ko")

# Windows Primary Language IDs -> IdleCrews concrete language codes
_WIN_PRIMARY_LANG_MAP: Dict[int, str] = {
    0x1E: "th",  # LANG_THAI
    0x11: "ja",  # LANG_JAPANESE
    0x04: "zh",  # LANG_CHINESE
    0x12: "ko",  # LANG_KOREAN
    0x09: "en",  # LANG_ENGLISH
}

_MAC_APPLE_LANG_CACHE: Optional[str] = None


def _match_locale_token(raw: str) -> str:
    low = (raw or "").strip().lower()
    if not low or low in ("c", "posix", "c.utf-8", "c.utf8"):
        return ""
    if low.startswith("th") or "thai" in low:
        return "th"
    if low.startswith("ja") or "japan" in low:
        return "ja"
    if low.startswith("zh") or "chinese" in low:
        return "zh"
    if low.startswith("ko") or "korean" in low:
        return "ko"
    if low.startswith("en") or "english" in low:
        return "en"
    return ""


def _detect_macos_apple_language() -> str:
    global _MAC_APPLE_LANG_CACHE
    if _MAC_APPLE_LANG_CACHE is not None:
        return _MAC_APPLE_LANG_CACHE
    found = ""
    try:
        out = subprocess.check_output(
            ["defaults", "read", "-g", "AppleLanguages"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=0.4,
        )
        for line in out.splitlines():
            tok = line.strip().strip('",() ')
            hit = _match_locale_token(tok)
            if hit:
                found = hit
                break
    except Exception:
        found = ""
    _MAC_APPLE_LANG_CACHE = found
    return found


def detect_os_language() -> str:
    """Detect the user's OS UI language locally (0 network, 0 AI tokens); defaults to 'en'."""
    if sys.platform == "win32":
        try:
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            primary = lang_id & 0x3FF
            if primary in _WIN_PRIMARY_LANG_MAP:
                return _WIN_PRIMARY_LANG_MAP[primary]
        except Exception:
            pass
    elif sys.platform == "darwin":
        hit = _detect_macos_apple_language()
        if hit:
            return hit

    for env_key in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        raw = os.environ.get(env_key) or ""
        if not raw:
            continue
        for part in raw.split(":"):
            hit = _match_locale_token(part)
            if hit:
                return hit

    try:
        loc = locale.getlocale()[0] or ""
        hit = _match_locale_token(loc)
        if hit:
            return hit
    except Exception:
        pass
    return "en"


def normalize_language(lang: object) -> str:
    """Strictly validate a requested language code against SUPPORTED_LANGS."""
    if not isinstance(lang, str):
        return "auto"
    low = lang.strip().lower()
    if low in SUPPORTED_LANGS:
        return low
    for code in CONCRETE_LANGS:
        if low.startswith(code + "-") or low.startswith(code + "_"):
            return code
    return "auto"


def resolve_language(lang: object) -> str:
    """Resolve 'auto' or any concrete code into one of ('en', 'th', 'ja', 'zh', 'ko')."""
    norm = normalize_language(lang)
    if norm == "auto":
        return detect_os_language()
    return norm


TRAY_STRINGS: Dict[str, Dict[str, str]] = {
    "en": {
        "tooltip": "IdleCrews Overlay",
        "show_overlay": "Show / Bring Overlay to Front",
        "auto_launch": "Auto-Launch with Antigravity",
        "only_ai": "Only on AI Apps (Hide on Alt+Tab/Desktop)",
        "click_through": "Click-Through (Ignore Mouse Clicks)",
        "dodge_mouse": "Dodge Mouse — Bouncy Ball (Hold Shift)",
        "auto_blank": "Auto-Park in Blank Space",
        "auto_blank_pinned": "Auto-Park in Blank Space (Pinned — Click to Resume)",
        "jump_another": "Jump to Another Blank Spot",
        "size_autofit": "Size: Auto-Fit Blank Space",
        "size_compact": "Size: Compact (480x360)",
        "size_medium": "Size: Medium (660x480)",
        "size_large": "Size: Large (840x600)",
        "mode_live": "Mode: Live (AI + GPU)",
        "mode_demo": "Mode: Demo Mode",
        "avatar_menu": "Avatar Theme & Outfits",
        "theme_smart_mix": "Theme: Smart Mix (Auto)",
        "theme_random_mix": "Theme: Full Random Mix (All 3)",
        "theme_explorer": "Theme: Mochi-Crew Explorer (A)",
        "theme_critter": "Theme: Plush Critter-Mochi (B)",
        "theme_astro": "Theme: Cozy Astro-Mochi Bot (C)",
        "theme_classic": "Theme: Classic Mochi",
        "outfit_topic": "Outfits: Match Session Topic",
        "outfit_random": "Outfits: Random Wardrobe",
        "shuffle_wardrobe": "Shuffle Wardrobe Now",
        "ui_theme_menu": "Appearance (Dark / Light)",
        "ui_theme_auto": "Auto (Follow Background)",
        "ui_theme_dark": "Dark Theme",
        "ui_theme_light": "Light Theme",
        "lang_menu": "Language (言語/中文/한국어/ไทย)",
        "lang_auto": "Auto (System Language)",
        "lang_en": "English",
        "lang_th": "ไทย (Thai)",
        "lang_ja": "日本語 (Japanese)",
        "lang_zh": "简体中文 (Chinese)",
        "lang_ko": "한국어 (Korean)",
        "priv_safe": "Privacy: Safe (0-Token Auto)",
        "priv_minimal": "Privacy: Minimal (Crew #1)",
        "priv_full": "Privacy: Full",
        "open_preview": "Open Full Preview & Telemetry",
        "open_logs": "Open Telemetry Logs Folder",
        "revoke_consent": "Revoke Screen Scan Permission",
        "exit": "Exit IdleCrews",
        "port_in_use_title": "IdleCrews — Port In Use",
        "port_in_use_msg": "IdleCrews could not bind localhost ports {p0}-{p1}.\nClose any conflicting server and try again.",
        "missing_deps_title": "IdleCrews — Missing Overlay Dependencies",
        "missing_deps_msg": (
            "IdleCrews Overlay requires optional Windows packages (missing: {mod}).\n\n"
            "Run Start_Overlay.bat (auto-installs dependencies), or run:\n"
            "  pip install -r requirements.txt\n\n"
            "You can also run Start_Preview.bat with ZERO extra packages."
        ),
        "consent_title": "IdleCrews — Permission for Auto-Park & Smart Dodge",
        "consent_text": (
            "Auto-Park in Blank Space and Smart Dodge let IdleCrews detect solid dark/white empty areas "
            "on your active window or monitor and match your background brightness.\n\n"
            "What it accesses:\n"
            "• Reads a tiny low-res grayscale thumbnail in RAM only (~5 ms)\n"
            "• NEVER saves screenshots to disk and NEVER sends images over the network\n"
            "• Uses 0 AI tokens (pure local pixel variance math)\n\n"
            "You can revoke this permission anytime from the Tray or Quick Menu.\n"
            "Allow IdleCrews to scan for blank spaces?"
        ),
    },
    "th": {
        "tooltip": "IdleCrews เพื่อนหน้าจอ",
        "show_overlay": "แสดง / ดึง Overlay มาด้านหน้า",
        "auto_launch": "เปิดอัตโนมัติพร้อม Antigravity",
        "only_ai": "แสดงเฉพาะบนแอป AI (ซ่อนตอนสลับหน้าต่าง)",
        "click_through": "คลิกทะลุได้ (ไม่รับคลิกเมาส์)",
        "dodge_mouse": "โดดหนีเมาส์แบบลูกบอล (กด Shift ค้างเพื่อจับ)",
        "auto_blank": "หาที่ว่างจอดอัตโนมัติ",
        "auto_blank_pinned": "หาที่ว่างจอด (ปักหมุดอยู่ — คลิกเพื่อกลับออโต้)",
        "jump_another": "ย้ายไปจุดว่างอื่นทันที",
        "size_autofit": "ขนาด: ปรับพอดีพื้นที่ว่างอัตโนมัติ",
        "size_compact": "ขนาด: เล็ก (480x360)",
        "size_medium": "ขนาด: กลาง (660x480)",
        "size_large": "ขนาด: ใหญ่ (840x600)",
        "mode_live": "โหมด: ใช้งานจริง (AI + GPU)",
        "mode_demo": "โหมด: เดโม (จำลองการทำงาน)",
        "avatar_menu": "ธีมตัวละครและชุด",
        "theme_smart_mix": "ธีม: คละออโต้",
        "theme_random_mix": "ธีม: สุ่มรวมทุกแบบ (3 สไตล์)",
        "theme_explorer": "ธีม: นักสำรวจโมจิ (A)",
        "theme_critter": "ธีม: สัตว์นุ่มฟู (B)",
        "theme_astro": "ธีม: หุ่นยนต์อวกาศ (C)",
        "theme_classic": "ธีม: คลาสสิก",
        "outfit_topic": "ชุด: เปลี่ยนตามหัวข้องาน",
        "outfit_random": "ชุด: สุ่มอิสระ",
        "shuffle_wardrobe": "สุ่มเปลี่ยนชุดและพร็อพใหม่",
        "ui_theme_menu": "ธีมสีหน้าต่าง (มืด / สว่าง)",
        "ui_theme_auto": "อัตโนมัติ (ตามพื้นหลัง)",
        "ui_theme_dark": "ธีมมืด (Dark)",
        "ui_theme_light": "ธีมสว่าง (Light)",
        "lang_menu": "ภาษา / Language",
        "lang_auto": "อัตโนมัติ (ตามภาษาเครื่อง)",
        "lang_en": "English",
        "lang_th": "ไทย",
        "lang_ja": "日本語 (ญี่ปุ่น)",
        "lang_zh": "简体中文 (จีน)",
        "lang_ko": "한국어 (เกาหลี)",
        "priv_safe": "ความเป็นส่วนตัว: ปลอดภัย (0 โทเคน)",
        "priv_minimal": "ความเป็นส่วนตัว: ปกปิดสูงสุด (Crew #1)",
        "priv_full": "ความเป็นส่วนตัว: แสดงเต็ม",
        "open_preview": "เปิดหน้าพรีวิวเต็มและสถิติ",
        "open_logs": "เปิดโฟลเดอร์ไฟล์ Log",
        "revoke_consent": "เพิกถอนสิทธิ์สแกนพื้นที่ว่าง",
        "exit": "ออกจาก IdleCrews",
        "port_in_use_title": "IdleCrews — พอร์ตถูกใช้งานอยู่",
        "port_in_use_msg": "IdleCrews ไม่สามารถเปิดพอร์ต {p0}-{p1} บนเครื่องได้\nกรุณาปิดโปรแกรมที่ใช้พอร์ตดังกล่าวแล้วลองใหม่",
        "missing_deps_title": "IdleCrews — ขาดแพ็กเกจเสริมของโหมด Overlay",
        "missing_deps_msg": (
            "โหมด Overlay บน Windows ต้องใช้แพ็กเกจเสริม (ไม่พบ: {mod})\n\n"
            "ดับเบิลคลิก Start_Overlay.bat (ติดตั้งให้อัตโนมัติ) หรือรัน:\n"
            "  pip install -r requirements.txt\n\n"
            "หรือเปิด Start_Preview.bat ได้ทันทีโดยไม่ต้องติดตั้งแพ็กเกจเพิ่ม"
        ),
        "consent_title": "IdleCrews — ขออนุญาตสแกนหาพื้นที่ว่าง",
        "consent_text": (
            "โหมดหาที่ว่างจอดอัตโนมัติและโหมดโดดหนีเมาส์ช่วยให้ IdleCrews ตรวจหาโซนว่าง "
            "บนหน้าต่างหรือหน้าจอที่ใช้งานอยู่ และปรับธีมสีตามพื้นหลัง\n\n"
            "สิ่งที่ระบบเข้าถึง:\n"
            "• อ่านภาพขาวดำย่อขนาดเล็กใน RAM เท่านั้น (~5 ms)\n"
            "• ไม่บันทึกภาพหน้าจอลงดิสก์ และไม่ส่งข้อมูลออกอินเทอร์เน็ต\n"
            "• ใช้ 0 AI Token (คำนวณความต่างพิกเซลในเครื่องล้วนๆ)\n\n"
            "คุณสามารถเพิกถอนสิทธิ์หรือปิดโหมดนี้ได้ตลอดเวลาในเมนู\n"
            "อนุญาตให้ IdleCrews สแกนหาพื้นที่ว่างหรือไม่?"
        ),
    },
    "ja": {
        "tooltip": "IdleCrews オーバーレイ",
        "show_overlay": "オーバーレイを最前面に表示",
        "auto_launch": "Antigravity と一緒に自動起動",
        "only_ai": "AIアプリ上のみ表示 (Alt+Tabで非表示)",
        "click_through": "クリック透過 (クリック無効)",
        "dodge_mouse": "マウス回避・バウンド移動 (Shift長押しで捕獲)",
        "auto_blank": "空きスペースへ自動配置",
        "auto_blank_pinned": "空きスペース自動配置 (固定中・クリックで再開)",
        "jump_another": "別の空きスペースへ移動",
        "size_autofit": "サイズ: 空きスペースに自動調整",
        "size_compact": "サイズ: 小 (480x360)",
        "size_medium": "サイズ: 中 (660x480)",
        "size_large": "サイズ: 大 (840x600)",
        "mode_live": "モード: ライブ (AI + GPU)",
        "mode_demo": "モード: デモモード",
        "avatar_menu": "アバター・衣装テーマ",
        "theme_smart_mix": "テーマ: スマートミックス (自動)",
        "theme_random_mix": "テーマ: 全ランダム (3種)",
        "theme_explorer": "テーマ: 探検モチ (A)",
        "theme_critter": "テーマ: ふわふわ動物モチ (B)",
        "theme_astro": "テーマ: 宇宙ロボモチ (C)",
        "theme_classic": "テーマ: クラシックモチ",
        "outfit_topic": "衣装: トピックに合わせる",
        "outfit_random": "衣装: ランダム着せ替え",
        "shuffle_wardrobe": "今すぐ衣装をシャッフル",
        "ui_theme_menu": "外観テーマ (ダーク / ライト)",
        "ui_theme_auto": "自動 (背景に合わせる)",
        "ui_theme_dark": "ダークテーマ",
        "ui_theme_light": "ライトテーマ",
        "lang_menu": "言語 / Language",
        "lang_auto": "自動 (OSの言語)",
        "lang_en": "English",
        "lang_th": "ไทย (タイ語)",
        "lang_ja": "日本語",
        "lang_zh": "简体中文 (中国語)",
        "lang_ko": "한국어 (韓国語)",
        "priv_safe": "プライバシー: セーフ (0トークン)",
        "priv_minimal": "プライバシー: 最小表示 (Crew #1)",
        "priv_full": "プライバシー: フル表示",
        "open_preview": "フルプレビュー・統計を開く",
        "open_logs": "ログフォルダを開く",
        "revoke_consent": "空き領域スキャン許可を取り消す",
        "exit": "IdleCrews を終了",
        "port_in_use_title": "IdleCrews — ポート使用中",
        "port_in_use_msg": "ローカルポート {p0}-{p1} を使用できませんでした。\n競合するアプリを閉じてから再試行してください。",
        "missing_deps_title": "IdleCrews — オーバーレイ依存関係が不足",
        "missing_deps_msg": (
            "Windows オーバーレイには追加パッケージが必要です (不足: {mod})。\n\n"
            "Start_Overlay.bat を実行する（自動インストール）か、次を実行してください:\n"
            "  pip install -r requirements.txt\n\n"
            "Start_Preview.bat なら追加パッケージ不要ですぐ起動できます。"
        ),
        "consent_title": "IdleCrews — 自動配置・スマート回避の画面スキャン許可",
        "consent_text": (
            "空きスペース自動配置とスマート回避をオンにすると、現在のウィンドウやモニター上の"
            "余白と背景の明るさを検出し、文字やパネルが重なるまで静かに待機します。\n\n"
            "動作内容:\n"
            "• メモリ(RAM)上でのみ低解像度グレースケールを解析 (~5ms)\n"
            "• スクリーンショットの保存や外部送信は一切行いません (AIトークン消費 0)\n"
            "• クイックメニューまたはシステムトレイからいつでも許可を取り消せます\n\n"
            "画面の空きスペース検出を許可しますか？"
        ),
    },
    "zh": {
        "tooltip": "IdleCrews 桌面伙伴",
        "show_overlay": "显示 / 置顶桌面伙伴",
        "auto_launch": "随 Antigravity 自动启动",
        "only_ai": "仅在 AI 应用上显示 (切屏自动隐藏)",
        "click_through": "鼠标穿透 (忽略点击)",
        "dodge_mouse": "弹球躲避鼠标 (按住 Shift 抓住)",
        "auto_blank": "自动停靠空白区域",
        "auto_blank_pinned": "自动停靠空白区域 (已固定 — 点击恢复)",
        "jump_another": "立即跳到其他空白处",
        "size_autofit": "大小: 自动适配空白区域",
        "size_compact": "大小: 小 (480x360)",
        "size_medium": "大小: 中 (660x480)",
        "size_large": "大小: 大 (840x600)",
        "mode_live": "模式: 实时监控 (AI + GPU)",
        "mode_demo": "模式: 演示模式",
        "avatar_menu": "角色主题与穿搭",
        "theme_smart_mix": "主题: 智能混搭 (自动)",
        "theme_random_mix": "主题: 全风格随机 (3系)",
        "theme_explorer": "主题: 探险团子 (A)",
        "theme_critter": "主题: 毛绒萌宠 (B)",
        "theme_astro": "主题: 太空机器人 (C)",
        "theme_classic": "主题: 经典团子",
        "outfit_topic": "穿搭: 按任务主题匹配",
        "outfit_random": "穿搭: 随机衣橱",
        "shuffle_wardrobe": "立即随机换装",
        "ui_theme_menu": "外观主题 (深色 / 浅色)",
        "ui_theme_auto": "自动 (跟随背景亮度)",
        "ui_theme_dark": "深色主题",
        "ui_theme_light": "浅色主题",
        "lang_menu": "语言 / Language",
        "lang_auto": "自动 (跟随系统语言)",
        "lang_en": "English",
        "lang_th": "ไทย (泰语)",
        "lang_ja": "日本語 (日语)",
        "lang_zh": "简体中文",
        "lang_ko": "한국어 (韩语)",
        "priv_safe": "隐私: 安全模式 (0 Token)",
        "priv_minimal": "隐私: 极简模式 (Crew #1)",
        "priv_full": "隐私: 完整显示",
        "open_preview": "打开完整预览与监控",
        "open_logs": "打开日志文件夹",
        "revoke_consent": "撤销屏幕空白检测权限",
        "exit": "退出 IdleCrews",
        "port_in_use_title": "IdleCrews — 端口被占用",
        "port_in_use_msg": "无法绑定本地端口 {p0}-{p1}。\n请关闭占用端口的程序后重试。",
        "missing_deps_title": "IdleCrews — 缺少悬浮窗依赖",
        "missing_deps_msg": (
            "Windows 透明悬浮窗需要可选依赖包 (缺少: {mod})。\n\n"
            "请双击 Start_Overlay.bat (自动安装)，或运行:\n"
            "  pip install -r requirements.txt\n\n"
            "您也可以直接运行 Start_Preview.bat (零依赖网页预览)。"
        ),
        "consent_title": "IdleCrews — 自动停靠与智能避让屏幕扫描权限",
        "consent_text": (
            "开启后，IdleCrews 会检测当前窗口或显示器上的空白区域与背景亮度，"
            "安静停靠并在被文字或面板遮挡时自动避让。\n\n"
            "隐私说明:\n"
            "• 仅在内存(RAM)中读取低分辨率灰度缩略图 (~5 ms)\n"
            "• 绝不保存截图到硬盘，绝不上传任何图片 (0 AI Token)\n"
            "• 可随时在快捷菜单或系统托盘中撤销此权限\n\n"
            "是否允许 IdleCrews 扫描屏幕空白区域？"
        ),
    },
    "ko": {
        "tooltip": "IdleCrews 오버레이",
        "show_overlay": "오버레이 표시 / 앞으로 가져오기",
        "auto_launch": "Antigravity 실행 시 자동 시작",
        "only_ai": "AI 앱에서만 표시 (창 전환 시 숨김)",
        "click_through": "클릭 통과 (클릭 무시)",
        "dodge_mouse": "마우스 회피 · 탱탱볼 (Shift 길게 눌러 잡기)",
        "auto_blank": "빈 공간 자동 배치",
        "auto_blank_pinned": "빈 공간 자동 배치 (고정됨 — 클릭하여 재개)",
        "jump_another": "다른 빈 공간으로 이동",
        "size_autofit": "크기: 빈 공간에 자동 맞춤",
        "size_compact": "크기: 작게 (480x360)",
        "size_medium": "크기: 보통 (660x480)",
        "size_large": "크기: 크게 (840x600)",
        "mode_live": "모드: 라이브 (AI + GPU)",
        "mode_demo": "모드: 데모 모드",
        "avatar_menu": "아바타 테마 및 의상",
        "theme_smart_mix": "테마: 스마트 믹스 (자동)",
        "theme_random_mix": "테마: 전체 랜덤 (3종)",
        "theme_explorer": "테마: 탐험가 모찌 (A)",
        "theme_critter": "테마: 복슬 동물 모찌 (B)",
        "theme_astro": "테마: 우주 로봇 모찌 (C)",
        "theme_classic": "테마: 클래식 모찌",
        "outfit_topic": "의상: 작업 주제에 맞춤",
        "outfit_random": "의상: 랜덤 코디",
        "shuffle_wardrobe": "지금 의상 랜덤 변경",
        "ui_theme_menu": "화면 테마 (다크 / 라이트)",
        "ui_theme_auto": "자동 (배경 밝기 맞춤)",
        "ui_theme_dark": "다크 테마",
        "ui_theme_light": "라이트 테마",
        "lang_menu": "언어 / Language",
        "lang_auto": "자동 (시스템 언어)",
        "lang_en": "English",
        "lang_th": "ไทย (태국어)",
        "lang_ja": "日本語 (일본어)",
        "lang_zh": "简体中文 (중국어)",
        "lang_ko": "한국어",
        "priv_safe": "프라이버시: 안전 (0 토큰)",
        "priv_minimal": "프라이버시: 최소 표시 (Crew #1)",
        "priv_full": "프라이버시: 전체 표시",
        "open_preview": "전체 미리보기 및 현황 열기",
        "open_logs": "로그 폴더 열기",
        "revoke_consent": "빈 공간 스캔 권한 철회",
        "exit": "IdleCrews 종료",
        "port_in_use_title": "IdleCrews — 포트 사용 중",
        "port_in_use_msg": "로컬 포트 {p0}-{p1}에 연결할 수 없습니다.\n충돌하는 프로그램을 종료한 후 다시 시도하세요.",
        "missing_deps_title": "IdleCrews — 오버레이 패키지 부족",
        "missing_deps_msg": (
            "Windows 투명 오버레이에는 선택 패키지가 필요합니다 (누락: {mod}).\n\n"
            "Start_Overlay.bat을 실행하거나(자동 설치) 다음을 실행하세요:\n"
            "  pip install -r requirements.txt\n\n"
            "Start_Preview.bat은 추가 설치 없이 바로 실행됩니다."
        ),
        "consent_title": "IdleCrews — 자동 배치 및 스마트 회피 화면 스캔 권한",
        "consent_text": (
            "켜면 현재 창이나 모니터의 빈 공간과 배경 밝기를 감지하여 "
            "텍스트나 창이 가리기 전까지 조용히 머물고 필요 시 부드럽게 이동합니다.\n\n"
            "접근 범위:\n"
            "• 메모리(RAM)에서만 저해상도 흑백 썸네일 분석 (~5 ms)\n"
            "• 스크린샷을 저장하거나 네트워크로 전송하지 않습니다 (AI 토큰 0)\n"
            "• 빠른 메뉴 또는 시스템 트레이에서 언제든 권한을 철회할 수 있습니다\n\n"
            "화면 빈 공간 스캔을 허용하시겠습니까?"
        ),
    },
}


def tr(lang: object, key: str) -> str:
    """Translate a tray/dialog key safely with guaranteed English fallback."""
    code = resolve_language(lang)
    table = TRAY_STRINGS.get(code) or TRAY_STRINGS["en"]
    return table.get(key) or TRAY_STRINGS["en"].get(key) or key


def tr_menu(lang: object, key: str) -> str:
    """Translate a Win32 menu label with '&' escaped as '&&' so InsertMenuItemW never strips it as a mnemonic."""
    return tr(lang, key).replace("&", "&&")
