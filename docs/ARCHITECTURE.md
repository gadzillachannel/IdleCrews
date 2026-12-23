# IdleCrews Architecture (v1.1)

> **Design Goal:** Ultra-lightweight, zero-AI-token, ~0 MB app VRAM 3D mini-crew desktop companion & overlay that visualizes live AI coding agents, subagent hierarchies, local GPU AI servers, and cross-agent communication in real time across Windows, macOS, and Linux.

> **Architecture Decisions:** See [DECISIONS.md](DECISIONS.md) for append-only Architecture Decision Records (ADRs) documenting major design choices, corrections, and time-bound constraints.

---

## 1. Three-Layer Modular Architecture

Decoupling **collection**, **state/privacy**, and **rendering** keeps core web preview 100% Python stdlib with zero build step and lets new AI tools plug in via either an adapter or the localhost webhook.

```text
+-------------------------------------------------------------------+
| Layer 1: Pluggable Agent Adapters (src/idlecrews/adapters/)       |
|  - antigravity.py : Read-only incremental transcript.jsonl tailer |
|  - claude_code.py : Read-only ~/.claude/projects/*/*.jsonl tailer |
|  - codex_cli.py   : Read-only ~/.codex/sessions/**/*.jsonl tailer |
|  - lmstudio_chat.py: Read-only ~/.lmstudio/conversations watcher  |
|  - local_ai.py    : Zero-stall localhost port + API probe         |
|                     (ComfyUI :8188/:8000, SD Forge :7860, Ollama, |
|                      LM Studio, KoboldCPP, llama.cpp)             |
|  - webhook.py     : Generic HTTP JSON bridge (Cursor, CI, chains) |
|  - demo.py        : Built-in interactive studio choreographer     |
+---------------------------------+---------------------------------+
                                  | Normalized CrewMember / CommPulse
                                  v
+-------------------------------------------------------------------+
| Layer 2: World Engine, Privacy & Local Bridge (src/idlecrews/)    |
|  - paths.py       : OS-native AppData / XDG / portable path root  |
|  - privacy.py     : 0-token path & sensitive-topic redaction      |
|  - engine.py      : State aggregation, parent/subagent linking,   |
|                     style/theme/language persistence              |
|  - telemetry.py   : Low-overhead RAM/CPU/poll/token audit logger  |
|  - server.py      : Hardened localhost HTTP + SSE server          |
|                     (Host allowlist, CSRF guard, security headers)|
+---------------------------------+---------------------------------+
                                  | Compact JSON snapshots (SSE)
                                  v
+-------------------------------------------------------------------+
| Layer 3: Canvas 2D 3D Stage & Native Desktop Overlay Shells       |
|  - ui/index.html  : Web preview, Quick Menu, Onboarding & Themes  |
|  - ui/i18n.js     : 5-language UI & Canvas dictionary             |
|  - ui/engine3d.js : 3D projection, camera, steering & squad math  |
|  - ui/stage/*.js  : Modular scenery, holo FX, poses, rigs, HUD    |
|  - overlay_win.py : Windows Chromium --app chroma-key overlay,    |
|    + blank_finder   Win32 SetWindowRgn framing, Tray & Auto-Park  |
|  - overlay_mac    : Single-file native Swift 0-TCC macOS overlay  |
|    (.swift)         (NSPanel + WKWebView + NSStatusItem Menu Bar) |
+-------------------------------------------------------------------+
```

---

## 2. How Adapters Collect Live Signals

### Antigravity Adapter (`src/idlecrews/adapters/antigravity.py`)
- Uses indexed SQLite discovery on `<app_root>/conversation_summaries.db` (read-only `mode=ro` with WAL-aware stat caching and `immutable=1` fallback) plus `<app_root>/annotations/<cid>.pbtxt` and `~/.gemini/config/projects/*.json` for instant live session titles, workspace URIs, project clustering, and subagent parent links — even without installing any hook.
- Reads `~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript.jsonl` *(with `brain/<id>/transcript.jsonl` fallback)* strictly in **read-only incremental byte-offset tail mode** (skipping unchanged files via `mtime` + `size`).
- Classifies tool calls (`edit_file`, `run_command`, `read_file`, `search_web`, `invoke_subagent`, `run_workflow`, `send_message`, `ask_question`, etc.) into normalized 3D crew activities and emits `CommPulse` arcs between captains, subagents, and peers.
- Optional opt-in Antigravity hook (`src/idlecrews/sync_titles.py`) powers **Auto-Launch with Antigravity** (and legacy title-sync fallback when `conversation_summaries.db` is absent), running under `python -S` (or frozen `IdleCrews.exe --sync-titles-hook`) in detached fail-open mode so it never blocks editor tool execution.

### LM Studio Chat Watcher (`src/idlecrews/adapters/lmstudio_chat.py`)
- Watches `~/.lmstudio/conversations/*.conversation.json` read-only (mtime-cached) so active LM Studio desktop GUI chats animate live on stage even when the `:1234` Local Server is turned off.

### Local AI Adapter (`src/idlecrews/adapters/local_ai.py`)
- Probes listening localhost ports first (`GetExtendedTcpTable` on Windows in ~0.1 ms; fast `connect_ex` on IPv4/IPv6 loopback on macOS/Linux) so closed ports cause **zero** timeout stalls.
- Supports custom ports via `OLLAMA_HOST`, `IDLECREWS_COMFYUI_PORT`, `IDLECREWS_SDWEBUI_PORT`, `IDLECREWS_LMSTUDIO_PORT`, `IDLECREWS_KOBOLD_PORT`, and `IDLECREWS_LLAMACPP_PORT`.
- When IDE sessions are active, Local AI workers appear on the Rim `LOCAL AI` station; when running standalone without IDE sessions, they are automatically promoted onto the main 3D stage as full interactive crews.

### Generic Webhook Adapter (`src/idlecrews/adapters/webhook.py`)
- Accepts `POST /api/event` JSON payloads from any external script or fail-open IDE hook (e.g., [`examples/cursor_hook.py`](../examples/cursor_hook.py) and [`examples/claude_code_hook.py`](../examples/claude_code_hook.py)), with isolated locking, strict field length bounds, and TTL expiry.

---

## 3. Native Desktop Overlay Shells & Packaging

### Windows Frameless Overlay (`overlay_win.py` + `blank_finder.py`)
- Launches a dedicated, isolated Chromium `--app` window (auto-detecting Edge → Chrome → Brave) with `--disable-gpu --disable-gpu-compositing --disable-direct-composition` (~0 MB app VRAM) and an isolated profile in `%LOCALAPPDATA%\IdleCrews\edge_profile`.
- **OBS Browser Source Mode (`?obs=1&fps=60`):** Disables UI chrome and keeps true 32-bit RGBA alpha transparency with full canvas glows and soft shadows (`transparentBg` is gated strictly to `?chroma=1`).
- Uses Win32 `LWA_COLORKEY` transparency + `DwmSetWindowAttribute` + DPI-aware `SetWindowRgn` clipping (calibrated from live page viewport chrome) for a genuinely borderless floating circular stage.
- **Auto-Park in Blank Space (Opt-In):** Samples a low-resolution grayscale thumbnail in RAM only (~5 ms, never saved to disk) using summed-area tables to locate clean quiet zones on supported AI host windows, then parks calmly until encroached.
- **Per-Monitor DPI & Recovery:** Tracks Win32 Per-Monitor DPI v2, recovers gracefully from monitor unplugs, screen locks (`Win+L`), fullscreen games, and port conflicts (`47821–47829`).
- **Windows Packaging (`packaging/`):** Standalone PyInstaller `--onedir` spec ([`IdleCrews.spec`](../packaging/IdleCrews.spec), [`version_info.txt`](../packaging/version_info.txt)) + per-user Inno Setup 6 installer ([`IdleCrews.iss`](../packaging/IdleCrews.iss), zero Admin UAC, adds `{app}` to User `PATH`, runs `IdleCrews.exe --uninstall-cleanup` on uninstall).

### macOS Zero-TCC Native Overlay (`packaging/macos/overlay_mac.swift`) & Homebrew Formula
- Single-file native Swift `NSPanel` + transparent `WKWebView` + `NSStatusItem` Menu Bar app compiled locally via Homebrew Formula ([`packaging/homebrew/idlecrews.rb.tmpl`](../packaging/homebrew/idlecrews.rb.tmpl) with embedded [`Info.plist`](../packaging/macos/Info.plist)) — **zero macOS TCC privacy prompts** (no Screen Recording, no Accessibility, zero Gatekeeper quarantine).
- Communicates with `ui/index.html` over the documented `WKScriptMessageHandler` / `window.__idlecrewsMacSync` protocol ([`packaging/macos/BRIDGE_CONTRACT.md`](../packaging/macos/BRIDGE_CONTRACT.md)), supporting drag/resize, size presets (`S`/`M`/`L`), Click-Through with live 3D hover cards, Bouncy-Ball Dodge Mouse + 3D FX, Only on AI Apps auto-hide/show, Click-to-Activate AI app, and Auto-Launch with Antigravity.

---

## 4. Security & Storage Boundaries

- **Network:** Strictly binds `127.0.0.1` by default (non-loopback requires explicit `--allow-lan`), enforces loopback `Host` header validation on GET/POST (anti-DNS-Rebinding), validates `Origin`/`Referer`/`Sec-Fetch-Site` + `Content-Type: application/json` on mutating POSTs, restricts `/api/privacy`, `/api/rename`, `/api/hooks/cursor`, `/api/hooks/antigravity`, and `/api/overlay/*` strictly to loopback clients, validates per-launch cryptographic `_overlay_token` (`secrets.compare_digest`), and sets `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`, and `X-Content-Type-Options: nosniff`.
- **Storage (`src/idlecrews/paths.py`):** Stores config (`overlay.json`, `overlay_mac.json`, `privacy.json`, `style.json`), logs (`telemetry.jsonl`, `overlay.pid`), and browser profiles in OS-native user data directories (`%LOCALAPPDATA%\IdleCrews`, `~/Library/Application Support/IdleCrews`, `~/.local/share/idlecrews`) with portable fallback when pre-existing `config/*.json` resides beside the app.

---

## 5. Folder Layout

```text
IdleCrews/
├── README.md                      # English documentation & Quick Start
├── README.th.md                   # Thai documentation (คู่มือภาษาไทย)
├── CHANGELOG.md                   # Release changelog
├── SECURITY.md                    # Security policy, Win32/AppKit transparency & privacy statement
├── LICENSE                        # GNU GPL-3.0
├── pyproject.toml
├── requirements.txt
├── Start_Overlay.bat              # Windows 1-click overlay launcher (auto-venv bootstrap)
├── Start_Preview.bat              # Windows 0-install browser preview launcher
├── Uninstall_Cleanup.bat          # Windows clean removal helper
├── Start_Mac.command              # macOS 1-click browser preview launcher
├── Start_Linux.sh                 # Linux browser / headless launcher
├── .github/
│   ├── ISSUE_TEMPLATE/            # Structured bug report form & contact links
│   └── workflows/                 # CI (ci.yml), Releases (release.yml), GitHub Pages (pages.yml)
├── docs/
│   ├── ARCHITECTURE.md            # This document
│   ├── DECISIONS.md               # Append-only Architecture Decision Records (ADRs)
│   └── assets/                    # Hero showcase screenshots (Dark, Light, Local AI)
├── packaging/
│   ├── IdleCrews.spec             # PyInstaller --onedir Windows build spec
│   ├── IdleCrews.iss              # Inno Setup 6 per-user Windows installer
│   ├── IdleCrews.ico              # App & installer icon
│   ├── version_info.txt           # Win32 PE version metadata
│   ├── launcher_entry.py          # PyInstaller frozen entrypoint
│   ├── homebrew/
│   │   └── idlecrews.rb.tmpl      # Homebrew Formula template (macOS 0-TCC Swift build)
│   └── macos/
│       ├── overlay_mac.swift      # Single-file native Swift 0-TCC floating overlay
│       ├── Info.plist             # Embedded Mach-O plist (LSUIElement + local networking)
│       └── BRIDGE_CONTRACT.md     # Python <-> WebView <-> Swift bridge specification
├── examples/
│   ├── claude_code_hook.py        # Fail-open Claude Code hook + --install/--uninstall
│   ├── claude_code_settings_snippet.json
│   ├── cursor_hook.py             # Fail-open Cursor / Grok Build hook + --install/--uninstall
│   ├── webhook_examples.ps1       # PowerShell webhook examples
│   └── webhook_examples.sh        # macOS/Linux curl webhook examples
├── tests/                         # Zero-dep unittest suite (security, privacy, adapters, hooks, overlay)
├── scripts/
│   ├── build_release_zip.py       # Clean allowlisted release ZIP packager + leak scanner
│   ├── build_release_notes.py     # CHANGELOG.md -> GitHub Release Notes builder
│   ├── build_windows_exe.py       # Standalone Windows EXE, Portable ZIP & Inno Setup builder
│   └── build_web_demo.py          # Zero-backend static Web Demo bundle builder
├── src/idlecrews/
│   ├── __init__.py
│   ├── __main__.py                # CLI entrypoint (`python -m idlecrews` / `idlecrews`)
│   ├── paths.py                   # Cross-OS writable data/profile/log directory resolver
│   ├── schema.py                  # Agent-agnostic CrewMember / CommPulse / WorldState
│   ├── engine.py                  # World state coordinator & style/theme/lang config
│   ├── privacy.py                 # 0-token local path & keyword redaction filter
│   ├── i18n.py                    # 5-language backend/tray i18n & OS locale detection
│   ├── telemetry.py               # Lightweight RAM/CPU/poll/token audit logger
│   ├── server.py                  # Hardened localhost HTTP + SSE bridge
│   ├── sync_titles.py             # Detached python -S Antigravity auto-launch & title sync hook
│   ├── overlay_win.py             # Windows frameless overlay, tray & window watchdog
│   ├── blank_finder.py            # Zero-token local blank-zone & dodge-spot scanner
│   ├── blank_report.py            # Local Auto-Park diagnostic report helper
│   └── adapters/
│       ├── __init__.py
│       ├── base.py
│       ├── antigravity.py
│       ├── claude_code.py
│       ├── codex_cli.py
│       ├── lmstudio_chat.py
│       ├── local_ai.py
│       ├── webhook.py
│       └── demo.py
└── ui/
    ├── index.html                 # Stage UI, Onboarding, Quick Menu, Light/Dark Themes
    ├── i18n.js                    # 5-language UI/Canvas dictionary (EN/TH/JA/ZH/KO)
    ├── engine3d.js                # 3D stage orchestrator, camera, steering & squad math
    ├── demo_static_shim.js        # Zero-backend simulator injected into GitHub Pages Web Demo
    └── stage/
        ├── primitives.js          # Shared math/shapes, roundRect polyfill & Registry API
        ├── world_scenery.js       # Stage floor, islands, lounge sofas & rim stations
        ├── holo_fx.js             # Ground work auras, sparks & 3D floating holo screens
        ├── crew_poses.js          # Style/topic resolver & 2-segment pose kinematics
        ├── crew_renderer.js       # 7-slot modular 3D character renderer
        └── labels_ui.js           # Name pills, speech/thought bubbles & hover cards
```

---

## 6. Extension API (`window.IdleCrewsRegistry`)

Built into `ui/stage/primitives.js` with zero runtime cost when unused, allowing external scripts to register custom outfits, hats, backpacks, handheld props, or planted 3D stage props without editing core renderer files:

- `IdleCrewsRegistry.registerHeadItem(id, fn)`
- `IdleCrewsRegistry.registerOutfit(id, fn)`
- `IdleCrewsRegistry.registerBackItem(id, fn)`
- `IdleCrewsRegistry.registerHandProp(id, fn)`
- `IdleCrewsRegistry.registerStageProp(id, fn)`
