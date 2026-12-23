# IdleCrews

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Live Web Demo](https://img.shields.io/badge/Live%20Web%20Demo-Try%20Now-0EA5E9.svg)](https://gadzillachannel.github.io/IdleCrews/)
[![Download Latest](https://img.shields.io/badge/Download-Latest%20Release-10B981.svg)](https://github.com/gadzillachannel/IdleCrews/releases/latest)
[![Zero AI Tokens](https://img.shields.io/badge/AI%20Tokens-0%20Local%20Only-10B981.svg)](#privacy-security--win32-api-transparency)
[![Languages](https://img.shields.io/badge/Languages-EN%20%7C%20%E0%B9%84%E0%B8%97%E0%B8%A2%20%7C%20%E6%97%A5%E6%9C%AC%E8%AA%9E%20%7C%20%E4%B8%AD%E6%96%87%20%7C%20%ED%95%9C%EA%B5%AD%EC%96%B4-38BDF8.svg)](README.th.md)

> **▶ [Try the Live Interactive 3D Web Demo (Browser — No Download)](https://gadzillachannel.github.io/IdleCrews/)** &nbsp;·&nbsp; **⬇ [Download 1-Click Windows Installer / Source ZIP](https://github.com/gadzillachannel/IdleCrews/releases/latest)**
>
> 🇹🇭 **ภาษาไทย:** **[ลองเล่นบนเว็บทันที (ไม่ต้องโหลด)](https://gadzillachannel.github.io/IdleCrews/)** · **[ดาวน์โหลดตัวติดตั้ง Windows 1 คลิก](https://github.com/gadzillachannel/IdleCrews/releases/latest)** · อ่านคู่มือภาษาไทยฉบับเต็มได้ที่ **[README.th.md](README.th.md)**

Zero-AI-token, ultra-lightweight **3D Mini-Crew Desktop Companion & Overlay** for AI coding sessions, subagents, local GPU AI servers, and multi-agent workflows.

![IdleCrews Dark Demo Studio](docs/assets/hero_demo_dark.png)

- **0 AI Tokens burned by IdleCrews** — pure read-only local transcript tailing, localhost probes, and local pixel math (no LLM calls, no cloud telemetry, zero outbound internet requests during runtime).
- **~0 MB app GPU VRAM** in Windows Overlay mode — launches Edge/Chrome/Brave with `--disable-gpu --disable-gpu-compositing --disable-direct-composition` and renders with a pure Canvas 2D vector engine (~0.3–1.5 ms/frame). Python backend uses ~25–35 MB RAM; the Chromium overlay renderer uses ~80–160 MB RAM.
- **Zero-config auto-detection** for **Antigravity IDE**, **Claude Code** (`~/.claude/projects/`), **OpenAI Codex CLI** (`~/.codex/sessions/`), **ComfyUI** (Portable `:8188` & Desktop `:8000`), **Automatic1111 / SD WebUI Forge** (`:7860` with live step progress), **Ollama** (`:11434`), **LM Studio** (`:1234`), **KoboldCPP** (`:5001`), and **llama.cpp** (`:8080`) — plus 1-click fail-open hook for **Grok Build (formerly Cursor)**, optional hook for **Claude Code**, and a generic localhost Webhook (`POST /api/event`).
- **OBS / Streamer Ready:** Point an OBS Browser Source at `http://127.0.0.1:47821/?obs=1&fps=60` for a crisp **true 32-bit transparent 60 FPS** 3D studio with zero UI chrome!
- **5 Languages built-in:** Auto-detect + English, ไทย (Thai), 日本語 (Japanese), 简体中文 (Chinese), 한국어 (Korean).
- **Auto / Dark / Light Appearance:** Matches your OS theme or (with opt-in Screen Scan) the brightness of the window behind the overlay.

| Light Theme | Standalone Local GPU AI Crew |
| :---: | :---: |
| ![IdleCrews Light Theme](docs/assets/hero_light_theme.png) | ![IdleCrews Local GPU AI](docs/assets/hero_local_ai.png) |

---

## Quick Start

### Option A — Windows 1-Click Standalone Installer (No Python Required — Recommended!)
1. Download **`IdleCrews-v*-windows-setup.exe`** (or **`IdleCrews-v*-windows-portable.zip`**) from **[GitHub Releases](https://github.com/gadzillachannel/IdleCrews/releases/latest)**.
2. Run the installer (installs per-user into `%LOCALAPPDATA%\Programs\IdleCrews` and adds it to your User `PATH` — **no Administrator UAC prompt needed**).
3. Launch **IdleCrews** from Start Menu (transparent overlay + system tray) or **IdleCrews (Demo Browser Preview)** *(works even if Live Mode is already running)*! All core features — including zero-Python **Grok Build (Cursor)** 1-click hook & **Auto-Launch with Antigravity** — work with zero Python installed *(only the optional `claude_code_hook.py` speed-boost script uses Python; Claude Code itself is already auto-detected with 0 hooks and 0 Python!)*.
   - *Windows SmartScreen note:* Because open-source community builds are unsigned until SignPath Foundation onboarding completes, Windows may show "Windows protected your PC" on first run — click **More info → Run anyway** (100% open-source GPL-3.0, built transparently on GitHub Actions with `SHA256SUMS.txt`).

### Option B — macOS Floating Overlay via Homebrew (Zero Privacy Permissions — Apple Silicon & Intel)
```bash
brew install gadzillachannel/tap/idlecrews
idlecrews
```
- Compiles the single-file native Swift transparent overlay (`NSStatusItem` Menu Bar + `NSPanel` + `WKWebView`) locally with **0 macOS privacy prompts** (no Screen Recording, no Accessibility, zero Gatekeeper quarantine).
- Includes drag/resize, size presets (`S`/`M`/`L`), Click-Through (with live 3D hover cards), **Auto-Launch with Antigravity**, **Only on AI Apps**, **Bouncy-Ball Dodge Mouse** (multi-hop physics + 3D squash/tilt FX), and click-to-focus AI app. *(Pixel-scanning Auto-Park / Jump to Blank Spot / Auto-Fit remain Windows-only to avoid recurring macOS Screen Recording prompts.)*
- *Notes:* Homebrew 7.x may prompt to trust third-party taps (`brew trust`). On older Intel (`x86_64`) Macs without prebuilt Homebrew `python@3.12` bottles, you can use **Option C (`IdleCrews-v*-source.zip` + `Start_Mac.command`)** below for instant Browser/OBS mode without compiling Python from source.

### Option C — Cross-Platform Source ZIP (Windows / macOS / Linux · Requires Python 3.9+)
- Download **`IdleCrews-v*-source.zip`** from **[GitHub Releases](https://github.com/gadzillachannel/IdleCrews/releases/latest)** and extract it first (`Extract All...`).
- **Windows:** Double-click **`Start_Overlay.bat`** (full transparent desktop overlay + system tray; creates private `.venv` automatically) or **`Start_Preview.bat`** (zero-install browser preview).
- **macOS (Fallback — Browser Preview & OBS Mode):**
  - Double-click **`Start_Mac.command`** (or in Terminal: `xattr -dr com.apple.quarantine . && chmod +x Start_Mac.command && ./Start_Mac.command`).
  - Opens the live 3D studio in your default browser (and supports transparent 60 FPS OBS Browser Source). Press **`Ctrl+C`** in Terminal to stop the local server.
  - *macOS Gatekeeper note:* On macOS 15 Sequoia+, if blocked on first launch, open **System Settings → Privacy & Security → Open Anyway**, or run the `xattr` one-liner above.
  - Or run directly: `PYTHONPATH=src python3 -m idlecrews --mode live`
- **Linux (Desktop & Headless — Browser Preview & OBS Mode):**
  - Run `chmod +x Start_Linux.sh && ./Start_Linux.sh` (prints the local URL automatically on headless/SSH servers).
  - Or install editable inside a virtual environment (PEP 668 safe on Debian/Ubuntu/Fedora): `python3 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/idlecrews --mode live`

### 🇹🇭 เริ่มใช้งานด่วน (ภาษาไทย)
1. **อยากลองเล่นก่อนใน 2 วินาที (ไม่ต้องโหลด):** เปิด **[Live Web Demo](https://gadzillachannel.github.io/IdleCrews/)**
2. **Windows (ง่ายสุด ไม่ต้องลง Python — ได้โหมด Overlay ลอยบนจอเต็มรูปแบบ):** โหลด **`IdleCrews-v*-windows-setup.exe`** จาก **[GitHub Releases](https://github.com/gadzillachannel/IdleCrews/releases/latest)** แล้วกดติดตั้งได้เลย *(หากขึ้นจอฟ้า SmartScreen กด **More info → Run anyway**)*
3. **macOS (โหมด Overlay ลอยบนจอแบบ 0 สิทธิ์ผ่าน Homebrew):** รัน `brew install gadzillachannel/tap/idlecrews && idlecrews` *(หรือใช้ `IdleCrews-v*-source.zip` + `Start_Mac.command` สำหรับโหมดเบราว์เซอร์ & OBS บน Intel Mac ที่ไม่มี bottle สำเร็จรูป)*
4. **Linux (โหมดเบราว์เซอร์ & OBS):** โหลด `IdleCrews-v*-source.zip` แตกไฟล์แล้วรัน **`./Start_Linux.sh`** *(กด `Ctrl+C` ใน Terminal เพื่อปิดเซิร์ฟเวอร์)*
5. อ่านคู่มือภาษาไทยฉบับเต็ม (รวมวิธีต่อ Claude Code / Grok Build (Cursor เดิม) / ComfyUI / OBS): **[README.th.md](README.th.md)**

---

## Connecting Your AI Tools & Local GPU Runtimes

IdleCrews detects most coding agents and local GPU runtimes **automatically with zero setup**:

| Tool / Runtime | Connection Method | Setup Needed |
| --- | --- | --- |
| **Antigravity IDE** | Read-only incremental tail of `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` *(with `brain/*/transcript.jsonl` fallback)* + local live metadata (`annotations/*.pbtxt`, `conversation_summaries.db`, `~/.gemini/config/projects/*.json`) | **Automatic (0 setup)** |
| **Claude Code** | Native read-only tail of `~/.claude/projects/*/*.jsonl` & `*/subagents/*.jsonl` | **Automatic (0 setup)** — optional instant hook: `idlecrews --install-claude-hook` *(Homebrew/pip)* or `python examples/claude_code_hook.py --install` *(Source ZIP; use `python3` on macOS/Linux)* |
| **OpenAI Codex CLI** *(beta / mock-tested)* | Native read-only tail of `~/.codex/sessions/**/*.jsonl` | **Automatic (0 setup)** |
| **ComfyUI** (Portable `:8188` / Desktop `:8000`) | Read-only `/queue` + `/history?max_items=1` probe (up to 4 MB workflows, fast Turbo jobs, model hints, queue count, standby crew) | **Automatic (0 setup)** (`IDLECREWS_COMFYUI_PORT` supported) |
| **Automatic1111 / SD WebUI Forge** (`:7860`) *(beta / mock-tested)* | Read-only `/sdapi/v1/progress` probe with real `%` & step counters (falls back to Gradio `/config` standby without `--api`) | **Automatic** *(add `--api` to `webui-user.bat` for live `%` & step progress; `IDLECREWS_SDWEBUI_PORT` supported)* |
| **Ollama** (`:11434` or `OLLAMA_HOST`) *(beta / mock-tested)* | Read-only `/api/ps` probe | **Automatic (0 setup)** |
| **LM Studio** (GUI Chat & `:1234`) | Read-only `~/.lmstudio/conversations/*.conversation.json` live chat watcher + `/api/v1/models` (`:1234` server) | **Automatic (0 setup)** *(works in LM Studio GUI chat even with Server OFF; enable Local Server `:1234` for VRAM model station)* |
| **KoboldCPP** (`:5001`) / **llama.cpp** (`:8080`) *(beta / mock-tested)* | Read-only localhost API probes (live active vs standby detection) | **Automatic (0 setup)** *(launch `llama-server` with `--slots` for active generation detection; without `--slots` it stays in standby)* |
| **Grok Build (formerly Cursor)** | Fail-open hook (1-click in **⚙️ Menu** on both Desktop Overlay & Browser Preview, **🔌 Connect AI Tool**, zero-Python PowerShell fallback on Windows `.exe`, or [`examples/cursor_hook.py`](examples/cursor_hook.py)) | **1 click in UI** (or `IdleCrews.exe --install-cursor-hook` on Windows, `idlecrews --install-cursor-hook` on Homebrew/pip, or `python3 examples/cursor_hook.py --install` from Source ZIP) |
| **Aider / Custom Pipelines** | Local Webhook `POST http://127.0.0.1:47821/api/event` | See [`examples/webhook_examples.ps1`](examples/webhook_examples.ps1) & [`examples/webhook_examples.sh`](examples/webhook_examples.sh) |

> **Verification Transparency:** **Antigravity IDE**, **Claude Code**, **Grok Build (Cursor)**, **ComfyUI**, and **LM Studio** have been live-tested end-to-end against real desktop binaries on Windows. Tools marked *(beta / mock-tested)* (**Codex CLI**, **A1111 / SD Forge**, **Ollama**, **KoboldCPP**, **llama.cpp**) are verified against their documented transcript/HTTP schemas via automated unit tests — feedback from real installations is welcome!
>
> **Fail-Open Hook Guarantee:** Click **⚡ Connect Grok Build (Cursor)** inside **⚙️ Menu** (available in both Desktop Overlay and Browser Preview) or **🔌 Connect AI Tool** — or run `IdleCrews.exe --install-cursor-hook` (added to User `PATH` by the 1-Click Installer; in already-open terminals or Portable ZIP use the full path `"%LOCALAPPDATA%\Programs\IdleCrews\IdleCrews.exe" --install-cursor-hook`), `idlecrews --install-cursor-hook` / `idlecrews --install-claude-hook` (Homebrew/pip), or `python examples/cursor_hook.py --install` / `python examples/claude_code_hook.py --install` (Source ZIP). Works identically for both **Grok Build desktop** and classic **Cursor** (`~/.cursor/hooks.json`). On Windows `.exe` builds without system Python, IdleCrews automatically installs a self-contained zero-Python PowerShell hook (`%LOCALAPPDATA%\IdleCrews\hooks\cursor_hook.ps1`). Every hook wraps execution in an outer shell fail-open guard (PowerShell `try/catch` on Windows, `[ -f ... ] ... || ...` on macOS/Linux) so even if you move, delete IdleCrews, or upgrade/remove Python/venv later, Claude Code and Grok Build / Cursor ALWAYS receive exit code `0` (and gating hooks emit `{"continue": true}` / `{"permission": "allow"}`) and are never interrupted. Remove anytime via the UI button, `--uninstall`, or `Uninstall_Cleanup.bat`.

### Webhook Payload Example (`POST /api/event`)
```bash
curl -X POST http://127.0.0.1:47821/api/event \
  -H "Content-Type: application/json" \
  -d '{"id":"my-agent-1","name":"Backend Agent","project":"API","activity":"coding","zone":"working","detail":"Refactoring auth","progress_pct":0.5}'
```
Supported `activity` values: `coding`, `terminal`, `reading`, `web`, `local_ai`, `generating`, `visual_qa`, `planning`, `thinking`, `commanding`, `communicating`, `waiting`, `idle`.
Supported `zone` values: `working`, `ready`, `briefing`. Optional fields: `parent_id` (spawns as a subagent behind its captain), `peer_to` & `peer_label` (triggers an animated peer message pulse). Sending a real event while in Demo Mode automatically wakes Live Mode (`"switched_to_live": true`).

---

## Streamer & OBS Browser Source Mode

Capture IdleCrews cleanly on YouTube (16:9), Twitch, or TikTok/Shorts/Reels (9:16) with **true 32-bit RGBA transparency**, full glows/shadows, and **zero UI chrome**:

1. Start IdleCrews (**IdleCrews** from Start Menu / `IdleCrews.exe`, `Start_Overlay.bat` / `Start_Preview.bat` on Windows Source ZIP, `Start_Mac.command` on macOS, or `./Start_Linux.sh` on Linux).
2. In OBS Studio, add a **Browser** source:
   - **URL:** `http://127.0.0.1:47821/?obs=1&fps=60&theme=dark` *(optional flags: `&lang=th`, `&theme=light`, `&orbit=0`, `&dim=0`, `&yaw=0`, `&pitch=0.74`, `&zoom=12.8`, `?clean=1`)*
   - **Width × Height:** `1280 × 720` (16:9) or `600 × 900` (9:16 vertical)
   - **Custom CSS:** Leave default transparent background.
3. For public streams, keep Privacy on **`🛡️ Safe`** (default — redacts personal topics/secrets while keeping Demo storytelling intact) or **`🕶️ Minimal`** (anonymizes all titles to `Crew #1` / `Project A`).

---

## Controls & Desktop Overlay Guide

- **Orbit 360°:** Left-drag anywhere on the 3D stage.
- **Zoom:** Mouse wheel / trackpad pinch-scroll.
- **Playful Reaction / Acknowledge:** Click any crew to make them hop & react; click a finished crew at the Center HUB to send them to rest in the Communal Lounge (and focus/activate the matching AI app on Windows & macOS Desktop Overlay).
- **Custom Alias:** Double-click any crew to rename them in a clean inline modal.
- **Move Overlay (Windows & macOS):** Drag the top-left `⋮⋮ Move` pill, or **Right-Drag / Middle-Drag / Shift+Left-Drag** directly on the stage.
- **Quick Settings Menu:** Right-click the stage (or click `⚙️ Menu`) to toggle Mode, Demo Actions, Avatar Theme, Appearance (Auto/Dark/Light), Language, Auto-Park *(Windows)*, Bouncy Dodge Mouse, Only on AI Apps, Auto-Launch with Antigravity, Click-Through, Size, Revoke Screen Scan *(Windows)*, or **`✕ Exit`**.
- **Unlocking Click-Through:** **Left-click** the IdleCrews System Tray icon on Windows (check the `^` overflow arrow near the clock) to unlock immediately, or click the IdleCrews **Menu Bar** icon on macOS and uncheck **`Click-Through (Ignore Mouse)`**.
- **Catching Bouncy Dodge Mouse:** Hold **`Shift`** to pause dodging and grab/click the overlay.

---

## Privacy, Security & Win32 API Transparency

See **[SECURITY.md](SECURITY.md)** and **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for full technical details.

- **Localhost-only by default:** Binds strictly to `127.0.0.1:47821` (refuses non-loopback `--host` unless `--allow-lan` is explicitly passed). Protected against DNS Rebinding (`Host` header validation) and Cross-Site POST CSRF (`Origin`/`Referer`/`Sec-Fetch-Site` + `Content-Type: application/json` enforcement). Even with `--allow-lan`, `/api/privacy`, `/api/rename`, `/api/hooks/cursor`, `/api/hooks/antigravity`, and `/api/overlay/*` remain strictly loopback-only.
- **Zero-Token Local Privacy Filter:** Starts in **`Safe`** mode by default — strips OS file paths, database URIs (`postgres://`, `mongodb+srv://`, `redis://`), IPv4 addresses, `host:port`, phone numbers, emails, API tokens (`sk-`, `sk_live_`, `whsec_`, `hf_`, `ghp_`, `gho_`, `npm_`, `glpat-`, `gsk_`, JWTs), and personal/financial keywords locally.
- **Win32 API Transparency (Windows Overlay Only — Inspectable Plain Python):**

| Windows API Used | Where | Exact Purpose & Scope |
| --- | --- | --- |
| `GetAsyncKeyState` (`VK_SHIFT`, mouse buttons) & `GetCursorPos` | `overlay_win.py` | Checks `VK_SHIFT` while Bouncy Dodge Mouse is active (so holding Shift catches the overlay), checks mouse button release (`VK_LBUTTON`/`RBUTTON`/`MBUTTON`) to recover stuck drags, and reads pointer coordinates for click-through hover cards & Dodge Mouse. Never logs keystrokes or reads typing keys. |
| `GetExtendedTcpTable` | `local_ai.py`, `sync_titles.py`, `examples/*_hook.py` | Lists listening local IPv4/IPv6 TCP ports in ~0.2 ms so closed ports skip HTTP probes instantly with zero lag. |
| `PIL.ImageGrab` (Opt-In Only) | `blank_finder.py` | **OFF by default.** Only runs after explicit user consent for Auto-Park / background-brightness sampling. Reads a tiny downscaled grayscale thumbnail in RAM (~5 ms), never writes images to disk, never uploads, and can be revoked anytime via **Quick Menu → `🔒 Revoke Scan`** or Tray. |
| `EnumWindows` / `psutil` | `overlay_win.py`, `blank_finder.py` | Finds supported AI host windows for "Only on AI Apps" / Auto-Park and manages IdleCrews's own isolated overlay Chromium profile PID cleanly on exit. |
| `OpenClipboard` / `SetClipboardData` (Write-Only on Click) | `server.py` | Only called when you explicitly click a **Copy** button or a ready crew card (to copy its display name) inside the no-activate Windows overlay so copy works reliably without stealing focus. Never reads clipboard contents. |

- **App Data Location:** User settings, caches, logs, and the isolated overlay browser profile are stored outside the app folder:
  - **Windows:** `%LOCALAPPDATA%\IdleCrews\`
  - **macOS:** `~/Library/Application Support/IdleCrews/`
  - **Linux:** `~/.local/share/idlecrews/` (or `$XDG_DATA_HOME/idlecrews`)
  - Override anytime with `IDLECREWS_DATA_DIR=/path/to/dir`.
- **Local Runtime & Debug Logs:** Lightweight local metrics (`logs/telemetry.jsonl`), instance PID (`logs/overlay.pid`), metadata caches (`config/session_*_cache.json`), and critical overlay lifecycle events (`logs/autoblank_debug.jsonl`) stay strictly local under your app data folder. Verbose diagnostic traces (`logs/sync_debug.jsonl` + full `win_diag` dumps) are OFF by default; enable with `--debug` or `IDLECREWS_DEBUG=1`.

---

## Development & Tests

Run the zero-dependency unit test suite locally:
```bash
# macOS / Linux
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
```powershell
# Windows PowerShell
$env:PYTHONPATH = "src"; python -m unittest discover -s tests -v
```
Common CLI flags (`python -m idlecrews --help`): `--mode live|demo`, `--overlay`, `--preview`, `--no-browser` *(on frozen Windows `IdleCrews.exe`, still shows a lightweight System Tray icon so it can be closed cleanly; set `IDLECREWS_NO_TRAY=1` for headless CI)*, `--port 47821`, `--host 127.0.0.1`, `--allow-lan`, `--debug`, `--install-claude-hook`, `--install-cursor-hook`, `--uninstall-cleanup`.

Architecture overview: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** · Release history: **[CHANGELOG.md](CHANGELOG.md)**

---

## Troubleshooting & Uninstall

- **Overlay not visible on Windows:** Left-click the IdleCrews icon in the Windows System Tray (check the **`^`** overflow tray near the clock) to bring it to the front, unlock Click-Through, and rescue `Only on AI Apps`.
- **Port `47821` busy:** Overlay & preview modes automatically handle busy ports (`47822–47829` or open the running instance), or pass `--port 47900`.
- **Uninstall / Clean Removal (Windows):**
  - If installed via **`IdleCrews-v*-windows-setup.exe`**: uninstall normally via **Windows Settings → Apps → Installed Apps → IdleCrews** (automatically stops the overlay, cleans hooks, and asks whether to remove `%LOCALAPPDATA%\IdleCrews\`).
  - If using the **Portable ZIP** or **Source ZIP**: double-click **`Uninstall_Cleanup.bat`** to stop IdleCrews, remove any optional Antigravity / Claude Code / Cursor hooks, and optionally delete `%LOCALAPPDATA%\IdleCrews\`. Then delete the IdleCrews folder.
- **Uninstall (macOS / Linux):**
  - If installed via Homebrew (macOS): run `idlecrews --uninstall-cleanup && brew uninstall idlecrews`, and optionally delete `~/Library/Application Support/IdleCrews`.
  - If using the Source ZIP (macOS / Linux): run `python3 examples/claude_code_hook.py --uninstall` / `python3 examples/cursor_hook.py --uninstall` (if enabled), `python3 src/idlecrews/sync_titles.py --uninstall-hook` (if enabled), and delete the IdleCrews folder plus `~/Library/Application Support/IdleCrews` (macOS) or `~/.local/share/idlecrews` (Linux).

---

## License

Licensed under the **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** — Copyright (c) 2026 **Gadzilla Channel**.

- Free to use, inspect, modify, and share (personal or workplace use).
- Any modified or redistributed build must remain open-source under **GPL-3.0** with original attribution intact.
- The **IdleCrews** name, branding, and channel assets remain the property of Gadzilla Channel and may not be used to impersonate official builds.
