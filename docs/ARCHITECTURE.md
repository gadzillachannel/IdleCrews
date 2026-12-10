# IdleCrews Architecture (v1.0)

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
| Layer 3: Canvas 2D 3D Stage & Optional Windows Overlay Shell      |
|  - ui/index.html  : Web preview, Quick Menu, Onboarding & Themes  |
|  - ui/i18n.js     : 5-language UI & Canvas dictionary             |
|  - ui/engine3d.js : 3D projection, camera, steering & squad math  |
|  - ui/stage/*.js  : Modular scenery, holo FX, poses, rigs, HUD    |
|  - overlay_win.py : Windows Chromium --app chroma-key overlay,    |
|    + blank_finder   Win32 SetWindowRgn framing, Tray & Auto-Park  |
+-------------------------------------------------------------------+
```

---

## 2. How Adapters Collect Live Signals

### Antigravity Adapter (`src/idlecrews/adapters/antigravity.py`)
- Reads `~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript.jsonl` strictly in **read-only incremental byte-offset tail mode** (skipping unchanged files via `mtime` + `size`).
- Classifies tool calls (`edit_file`, `run_command`, `read_file`, `search_web`, `invoke_subagent`, `send_message`, `ask_question`, etc.) into normalized 3D crew activities and emits `CommPulse` arcs between captains, subagents, and peers.
- Optional opt-in title sync (`src/idlecrews/sync_titles.py`) runs under `python -S` in detached background mode with adaptive cooldowns so it never blocks editor tool execution.

### Local AI Adapter (`src/idlecrews/adapters/local_ai.py`)
- Probes listening localhost ports first (`GetExtendedTcpTable` on Windows in ~0.1 ms; fast `connect_ex` on IPv4/IPv6 loopback on macOS/Linux) so closed ports cause **zero** timeout stalls.
- Supports custom ports via `OLLAMA_HOST`, `IDLECREWS_COMFYUI_PORT`, `IDLECREWS_SDWEBUI_PORT`, `IDLECREWS_LMSTUDIO_PORT`, `IDLECREWS_KOBOLD_PORT`, and `IDLECREWS_LLAMACPP_PORT`.
- When IDE sessions are active, Local AI workers appear on the Rim `LOCAL AI` station; when running standalone without IDE sessions, they are automatically promoted onto the main 3D stage as full interactive crews.

### Generic Webhook Adapter (`src/idlecrews/adapters/webhook.py`)
- Accepts `POST /api/event` JSON payloads from any external script or IDE hook (e.g., [`examples/claude_code_hook.py`](../examples/claude_code_hook.py)), with strict field length bounds and TTL expiry.

---

## 3. Windows Frameless Overlay Shell (`overlay_win.py` + `blank_finder.py`)

- Launches a dedicated, isolated Chromium `--app` window (auto-detecting Edge → Chrome → Brave) with `--disable-gpu --disable-gpu-compositing --disable-direct-composition` (~0 MB app VRAM) and an isolated profile in `%LOCALAPPDATA%\IdleCrews\edge_profile`.
- **OBS Browser Source Mode (`?obs=1&fps=60`):** Disables UI chrome and keeps true 32-bit RGBA alpha transparency with full canvas glows and soft shadows (`transparentBg` is gated strictly to `?chroma=1`).
- Uses Win32 `LWA_COLORKEY` transparency + `DwmSetWindowAttribute` + DPI-aware `SetWindowRgn` clipping (calibrated from live page viewport chrome) for a genuinely borderless floating circular stage.
- **Auto-Park in Blank Space (Opt-In):** Samples a low-resolution grayscale thumbnail in RAM only (~5 ms, never saved to disk) using summed-area tables to locate clean quiet zones on supported AI host windows, then parks calmly until encroached.
- **Per-Monitor DPI & Recovery:** Tracks Win32 Per-Monitor DPI v2, recovers gracefully from monitor unplugs, screen locks (`Win+L`), fullscreen games, and port conflicts (`47821–47829`).

---

## 4. Security & Storage Boundaries

- **Network:** Strictly binds `127.0.0.1` by default (non-loopback requires explicit `--allow-lan`), enforces loopback `Host` header validation on GET/POST (anti-DNS-Rebinding), validates `Origin`/`Referer`/`Sec-Fetch-Site` + `Content-Type: application/json` on mutating POSTs, restricts `/api/privacy`, `/api/rename`, `/api/hooks/cursor`, and `/api/overlay/*` strictly to loopback clients, validates per-launch cryptographic `_overlay_token` (`secrets.compare_digest`), and sets `X-Frame-Options: DENY`, `Content-Security-Policy: frame-ancestors 'none'`, and `X-Content-Type-Options: nosniff`.
- **Storage (`src/idlecrews/paths.py`):** Stores config, logs, and browser profiles in OS-native user data directories (`%LOCALAPPDATA%\IdleCrews`, `~/Library/Application Support/IdleCrews`, `~/.local/share/idlecrews`) with portable fallback when pre-existing `config/*.json` resides beside the app.

---

## 5. Folder Layout

```text
IdleCrews/
├── README.md
├── LICENSE
├── pyproject.toml
├── requirements.txt
├── Start_Overlay.bat              # Windows 1-click overlay launcher (auto-venv bootstrap)
├── Start_Preview.bat              # Windows 0-install browser preview launcher
├── Uninstall_Cleanup.bat          # Windows clean removal helper
├── Start_Mac.command              # macOS 1-click browser preview launcher
├── Start_Linux.sh                 # Linux browser / headless launcher
├── docs/
│   ├── ARCHITECTURE.md            # This document
│   └── assets/                    # Hero showcase screenshots (Dark, Light, Local AI)
├── examples/
│   ├── claude_code_hook.py        # Fail-open Claude Code hook + --install/--uninstall
│   ├── claude_code_settings_snippet.json
│   ├── cursor_hook.py             # Fail-open Cursor hook + --install/--uninstall
│   ├── webhook_examples.ps1       # PowerShell webhook examples
│   └── webhook_examples.sh        # macOS/Linux curl webhook examples
├── tests/                         # Zero-dep unittest suite (security, privacy, adapters, hooks)
├── scripts/
│   ├── build_release_zip.py       # Clean allowlisted release ZIP packager + leak scanner
│   ├── build_windows_exe.py       # Standalone Windows EXE, Portable ZIP & Inno Setup builder
│   └── build_web_demo.py          # Zero-backend static Web Demo bundle builder
├── src/idlecrews/
│   ├── __init__.py
│   ├── __main__.py                # CLI entrypoint (`python -m idlecrews`)
│   ├── paths.py                   # Cross-OS writable data/profile/log directory resolver
│   ├── schema.py                  # Agent-agnostic CrewMember / CommPulse / WorldState
│   ├── engine.py                  # World state coordinator & style/theme/lang config
│   ├── privacy.py                 # 0-token local path & keyword redaction filter
│   ├── i18n.py                    # 5-language backend/tray i18n & OS locale detection
│   ├── telemetry.py               # Lightweight RAM/CPU/poll/token audit logger
│   ├── server.py                  # Hardened localhost HTTP + SSE bridge
│   ├── sync_titles.py             # Detached python -S optional Antigravity title sync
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
