# Security Policy

## Local-Only Design

IdleCrews is engineered as a strictly local desktop companion:

- **Zero AI tokens & zero telemetry:** IdleCrews never calls external LLM APIs, never phones home, and performs zero outbound network requests during normal operation.
- **Loopback binding by default:** The embedded HTTP/SSE server binds exclusively to `127.0.0.1:47821` and refuses non-loopback `--host` addresses unless the user explicitly passes `--allow-lan`.
- **Hardened localhost HTTP server (`src/idlecrews/server.py`):**
  - Enforces loopback `Host` header validation on GET and POST requests (mitigates DNS rebinding).
  - Enforces `Origin` / `Referer` / `Sec-Fetch-Site` + `Content-Type: application/json` validation on mutating POST endpoints (mitigates cross-site request forgery).
  - Rejects non-finite JSON constants (`NaN`, `Infinity`), oversized payloads, and path traversal attempts.
  - Emits `X-Frame-Options: DENY`, `Content-Security-Policy` (`frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, and `Referrer-Policy: no-referrer`.
  - Even when `--allow-lan` is explicitly enabled, `/api/privacy`, `/api/rename`, `/api/hooks/cursor`, `/api/hooks/antigravity`, and `/api/overlay/*` remain restricted strictly to loopback clients. Note that enabling `--allow-lan` intentionally allows LAN peers on your trusted local network to view the stage, toggle display mode/theme/language, trigger Demo actions, and post webhook events to `/api/event` — do not enable `--allow-lan` on untrusted public Wi-Fi.
- **Overlay authentication token:** When the Windows or macOS Desktop Overlay is active, viewport metrics (`/api/overlay/viewport`), opt-in screen-scan consent grants (`/api/overlay/blank`, `/api/overlay/settings` with `consent_granted`), log-folder open actions (`action: "open_logs"`), Antigravity hook changes (`auto_launch_with_antigravity` / `/api/hooks/antigravity`), Cursor hook toggles (`/api/hooks/cursor`), and clipboard writes (`/api/overlay/clipboard`) strictly verify the per-launch cryptographic `_overlay_token` using constant-time `secrets.compare_digest` (returning HTTP `403` on missing/invalid tokens). Consent revocation (`revoke_consent`) remains intentionally permitted on loopback so users can always disable screen scanning cleanly.
- **Opt-in screen scan (`blank_finder.py`):** Disabled by default. Requires explicit user consent, reads only a low-resolution grayscale thumbnail in RAM (~5 ms), never writes images to disk, never uploads data, and can be revoked anytime from Quick Menu (`Revoke Scan`) or System Tray.
- **Zero-token local privacy redaction (`privacy.py`):** Defaults to `Safe` mode, redacting OS file paths, database & network URIs (`postgres://`, `mongodb+srv://`, `redis://`, `s3://`, `gs://`, `ssh://`, `ws://`, `wss://`), IPv4 addresses, `host:port`, emails, phone numbers, payment card / national ID numbers, API tokens (`sk-`, `sk_live_`, `whsec_`, `hf_`, `ghp_`, `gho_`, `npm_`, `glpat-`, `gsk_`, JWTs), and sensitive topic keywords locally before rendering UI labels.

## Local Files Accessed (Read-Only Monitoring vs User Data)

IdleCrews reads ONLY local session metadata from your AI tools to drive animations — never sends contents anywhere:

| Path | Mode | Purpose |
| --- | --- | --- |
| `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` *(+ `brain/*/transcript.jsonl` fallback & sibling `antigravity-ide` / `antigravity-cli` dirs)* | Read-only (incremental tail) | Antigravity IDE active turn, tool activity, subagents & peer events |
| `~/.gemini/antigravity/annotations/*.pbtxt` & `conversation_summaries.db` *(+ sibling `antigravity-ide` / `antigravity-cli`)* | Read-only (`mode=ro`) | Live Antigravity session titles, workspace URIs & parent subagent links |
| `~/.gemini/config/projects/*.json` | Read-only | Official Antigravity project names for accurate island grouping |
| `~/.claude/projects/*/*.jsonl` & `*/subagents/*.jsonl` | Read-only (incremental tail) | Claude Code live sessions, `TodoWrite` progress & subagents |
| `~/.codex/sessions/**/*.jsonl` | Read-only (incremental tail) | OpenAI Codex CLI live sessions & tool calls |
| `~/.lmstudio/conversations/*.conversation.json` | Read-only (mtime-cached) | LM Studio desktop chat live turn status, model & token count |
| `~/.cursor/hooks.json`, `~/.gemini/config/hooks.json`, `~/.claude/settings.json` | Read / Write (**Opt-In Only**) | Modified ONLY when you explicitly enable the Cursor / Grok Build hook, Auto-Launch with Antigravity, or optional Claude Code hook; cleanly removed via UI toggle, `--uninstall`, or `--uninstall-cleanup` |
| `%LOCALAPPDATA%\IdleCrews\` *(or macOS/Linux app data dir)* | Read / Write | User settings (`config/overlay.json`, `config/overlay_mac.json`, `config/privacy.json`, `config/style.json`), local session metadata caches (`config/session_*_cache.json`), optional zero-Python Cursor hook (`hooks/cursor_hook.ps1`), isolated overlay browser profile, lightweight local runtime files (`logs/telemetry.jsonl`, `logs/overlay.pid`, critical `logs/autoblank_debug.jsonl` events), and opt-in `--debug` verbose traces (`logs/sync_debug.jsonl`) |

## Windows API Usage (Desktop Overlay Only)

On Windows, the optional native overlay (`src/idlecrews/overlay_win.py` and `src/idlecrews/blank_finder.py`) uses only minimal window/cursor/port APIs:

| Win32 API | Purpose | What It NEVER Does |
| --- | --- | --- |
| `GetAsyncKeyState` (`VK_LBUTTON` / `VK_RBUTTON` / `VK_MBUTTON` + `VK_SHIFT` only) | Detect active mouse drag/click or held `Shift` key so you can catch/pause Dodge Mouse | **Never** reads typing keys (`A–Z`, `0–9`, symbols) or logs keystrokes |
| `GetCursorPos` | Read cursor coordinates for Smart Dodge Mouse & drag handling | Never records or transmits pointer history |
| `GetExtendedTcpTable` (`iphlpapi`) | Fast (~0.2 ms) local listening IPv4/IPv6 port check so closed localhost probes & fail-open hooks skip immediately | Never scans remote hosts or network traffic |
| `EnumWindows` / `GetWindowRect` / `GetWindowText` / `AttachThreadInput` | Locate open AI IDE / Local AI window bounds for docking and bring your clicked IDE window to the front | Never injects into or modifies other apps |
| `PIL.ImageGrab` / GDI `BitBlt` (strictly **opt-in**, off by default) | Read a low-res grayscale thumbnail in RAM (~5 ms) to find calm blank space & auto-match light/dark theme | Never saves screenshots to disk or sends data over the network |
| `OpenClipboard` / `SetClipboardData` (user-click only) | Write copied command/URL text or a clicked ready crew's display name reliably from the no-activate Windows overlay (`POST /api/overlay/clipboard`) | Never reads existing clipboard contents or runs automatically |

## macOS AppKit API Usage (Zero-TCC Manual Overlay Only)

On macOS, the optional single-file Swift overlay (`packaging/macos/overlay_mac.swift`, installed via Homebrew) requires **zero macOS TCC privacy permissions** (never requests Screen Recording, Accessibility, or Input Monitoring):

| AppKit / Foundation API | Purpose | What It NEVER Does |
| --- | --- | --- |
| `NSPanel` / `WKWebView` / `NSStatusItem` | Transparent borderless floating panel + Menu Bar icon (loopback URLs only; external links open in default browser) | Never captures pixels or injects into other windows |
| `NSWorkspace.didActivateApplicationNotification`, `NSRunningApplication.activate` & `NSWorkspace.openApplication` | Optional **Only on AI Apps** auto-hide/show (matches frontmost app bundle/name) & click-to-activate AI app | Never reads window titles, tabs, or document contents |
| `NSEvent.mouseLocation` / `pressedMouseButtons` / `modifierFlags` + `NSScreen.visibleFrame` | Optional **Bouncy-Ball Dodge Mouse**, Click-Through 3D hover cards & multi-monitor screen clamping | Never registers global event taps or reads keyboard typing |

## Privacy Policy & Network Statement

> **This program will not transfer any information to other networked systems unless specifically requested by the user or the person installing or operating it.**

- No analytics, telemetry upload, crash reporting, license checks, or external API calls are performed.
- Local third-party tool detection probes strictly `127.0.0.1` / `::1` loopback ports only.
- All release artifacts are built transparently from this public GPL-3.0 repository via GitHub Actions (`.github/workflows/release.yml`) with published `SHA256SUMS.txt`.

## Supported Versions

| Version | Supported |
| --- | :---: |
| 1.x | Yes |

## Reporting a Vulnerability

If you discover a security or privacy issue in IdleCrews, please report it responsibly by opening a private security advisory on the repository (or contacting Gadzilla Channel directly) with reproduction steps. Please avoid publishing exploit details before a fix is released.
