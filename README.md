# IdleCrews

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-3776AB.svg)](https://www.python.org/downloads/)
[![Zero AI Tokens](https://img.shields.io/badge/AI%20Tokens-0%20Local%20Only-10B981.svg)](#privacy-security--win32-api-transparency)
[![Languages](https://img.shields.io/badge/Languages-EN%20%7C%20%E0%B9%84%E0%B8%97%E0%B8%A2%20%7C%20%E6%97%A5%E6%9C%AC%E8%AA%9E%20%7C%20%E4%B8%AD%E6%96%87%20%7C%20%ED%95%9C%EA%B5%AD%EC%96%B4-38BDF8.svg)](README.th.md)

> 🇹🇭 **ภาษาไทย:** อ่านคู่มือภาษาไทยแบบละเอียดได้ที่ **[README.th.md](README.th.md)** — แตกไฟล์ ZIP ให้เรียบร้อย แล้วดับเบิลคลิก **`Start_Overlay.bat`** (Windows) หรือ **`Start_Mac.command`** (macOS) กดปุ่ม **`▶ ลองโหมดเดโม`** เล่นได้ทันที!

Zero-AI-token, ultra-lightweight **3D Mini-Crew Desktop Companion & Overlay** for AI coding sessions, subagents, local GPU AI servers, and multi-agent workflows.

![IdleCrews Dark Demo Studio](docs/assets/hero_demo_dark.png)

- **0 AI Tokens burned by IdleCrews** — pure read-only local transcript tailing, localhost probes, and local pixel math (no LLM calls, no cloud telemetry, zero outbound internet requests during runtime).
- **~0 MB app GPU VRAM** in Windows Overlay mode — launches Edge/Chrome/Brave with `--disable-gpu --disable-gpu-compositing --disable-direct-composition` and renders with a pure Canvas 2D vector engine (~0.3–1.5 ms/frame). Python backend uses ~25–35 MB RAM; the Chromium overlay renderer uses ~80–160 MB RAM.
- **Zero-config auto-detection** for **Antigravity IDE**, **Claude Code** (`~/.claude/projects/`), **OpenAI Codex CLI** (`~/.codex/sessions/`), **ComfyUI** (Portable `:8188` & Desktop `:8000`), **Automatic1111 / SD WebUI Forge** (`:7860` with live step progress), **Ollama** (`:11434`), **LM Studio** (`:1234`), **KoboldCPP** (`:5001`), and **llama.cpp** (`:8080`) — plus 1-command hooks for **Cursor** & **Claude Code** and a generic localhost Webhook (`POST /api/event`).
- **OBS / Streamer Ready:** Point an OBS Browser Source at `http://127.0.0.1:47821/?obs=1&fps=60` for a crisp **true 32-bit transparent 60 FPS** 3D studio with zero UI chrome!
- **5 Languages built-in:** Auto-detect + English, ไทย (Thai), 日本語 (Japanese), 简体中文 (Chinese), 한국어 (Korean).
- **Auto / Dark / Light Appearance:** Matches your OS theme or (with opt-in Screen Scan) the brightness of the window behind the overlay.

| Light Theme | Standalone Local GPU AI Crew |
| :---: | :---: |
| ![IdleCrews Light Theme](docs/assets/hero_light_theme.png) | ![IdleCrews Local GPU AI](docs/assets/hero_local_ai.png) |

---

## Requirements

- **Python 3.8+** ([Download Python](https://www.python.org/downloads/) — on Windows, check **"Add python.exe to PATH"**).
- **Core / Web Preview (Windows, macOS, Linux):** Zero third-party packages required (pure Python standard library).
- **Windows Frameless Overlay Mode (optional):** `Start_Overlay.bat` automatically creates an isolated virtual environment under `%LOCALAPPDATA%\IdleCrews\.venv` on first run and installs `requirements.txt` (`psutil`, `Pillow`, `pystray`, `pywin32`), falling back gracefully to Web Preview if offline.

---

## Quick Start

### Windows (10 / 11)
> **Important:** Right-click the downloaded `.zip` and choose **Extract All...** first before running `.bat` scripts!

1. **Frameless Transparent Desktop Overlay + System Tray (Recommended):**
   Double-click **`Start_Overlay.bat`**.
   - First launch automatically sets up its private `.venv` in `%LOCALAPPDATA%\IdleCrews\.venv` (~15–30 seconds once; instant thereafter).
   - *Windows SmartScreen note:* Because `.bat` files from GitHub ZIPs are unsigned, Windows may show "Windows protected your PC" on first run — click **More info → Run anyway**, or inspect the plain-text script before running.
2. **Zero-Install Browser Preview & Telemetry Studio:**
   Double-click **`Start_Preview.bat`** (opens `http://127.0.0.1:47821/`).
3. **Instant Demo Mode:**
   If no AI session is active yet, click **`▶ Try Demo Mode`** (or switch language at the top of the welcome card), or run:
   ```bat
   Start_Preview.bat --mode demo
   ```

### 🇹🇭 เริ่มใช้งานด่วน (ภาษาไทย)
1. แตกไฟล์ ZIP (`Extract All...`) ออกเป็นโฟลเดอร์ปกติก่อน (ห้ามกดรันข้างใน ZIP)
2. ดับเบิลคลิก **`Start_Overlay.bat`** (Windows) หรือ **`Start_Mac.command`** (macOS) — หากขึ้นหน้าต่างสีฟ้าของ Windows SmartScreen ให้กด **More info → Run anyway**
3. หากยังไม่ได้เปิดแอป AI อยู่ ให้กดเลือก **`ไทย`** ด้านบนการ์ด แล้วกด **`▶ ลองโหมดเดโม`** เพื่อดูน้องๆ 3D ทำงานและเดินคุยกันได้เลย!
4. ต้องการปิดแอปบน Windows: คลิกขวาที่พื้นหลังน้องๆ → กดปุ่ม **`✕ ปิดแอป`** ด้านล่างเมนู หรือคลิกขวาไอคอนที่มุมขวาล่างใกล้เวลา (กดลูกศร **`^`** หากซ่อนอยู่) → **`ออกจาก IdleCrews`**
5. อ่านคู่มือภาษาไทยฉบับเต็ม (รวมวิธีต่อ Claude Code / Cursor / ComfyUI / OBS): **[README.th.md](README.th.md)**

### macOS (Intel & Apple Silicon)
- Double-click **`Start_Mac.command`** (or in Terminal: `chmod +x Start_Mac.command && ./Start_Mac.command`).
- *macOS Gatekeeper note:* If macOS blocks a downloaded `.command` file on first run, **Right-click → Open** (or run `xattr -d com.apple.quarantine Start_Mac.command`).
- Or run directly:
  ```bash
  PYTHONPATH=src python3 -m idlecrews --mode live
  ```

### Linux (Desktop & Headless)
- Run **`./Start_Linux.sh`** (or `chmod +x Start_Linux.sh && ./Start_Linux.sh`).
- On headless/SSH machines without `DISPLAY`/`WAYLAND_DISPLAY`, IdleCrews prints the URL instead of launching a browser.
- Or install editable via pip:
  ```bash
  pip install -e .
  idlecrews --version
  idlecrews --mode live
  ```

---

## Connecting Your AI Tools & Local GPU Runtimes

IdleCrews detects most coding agents and local GPU runtimes **automatically with zero setup**:

| Tool / Runtime | Connection Method | Setup Needed |
| --- | --- | --- |
| **Antigravity IDE** | Read-only incremental tail of `~/.gemini/antigravity/brain/*/transcript.jsonl` | **Automatic (0 setup)** |
| **Claude Code** | Native read-only tail of `~/.claude/projects/*/*.jsonl` & `*/subagents/*.jsonl` | **Automatic (0 setup)** — optional instant hook: `python examples/claude_code_hook.py --install` *(use `python3` on macOS/Linux)* |
| **OpenAI Codex CLI** | Native read-only tail of `~/.codex/sessions/**/*.jsonl` | **Automatic (0 setup)** |
| **ComfyUI** (Portable `:8188` / Desktop `:8000`) | Read-only `/queue` probe (up to 4 MB workflows, model hints, queue count, standby crew) | **Automatic (0 setup)** (`IDLECREWS_COMFYUI_PORT` supported) |
| **Automatic1111 / SD WebUI Forge** (`:7860`) | Read-only `/sdapi/v1/progress` probe with real `%` & step counters (falls back to Gradio `/config` standby without `--api`) | **Automatic** *(add `--api` to `webui-user.bat` for live `%` & step progress; `IDLECREWS_SDWEBUI_PORT` supported)* |
| **Ollama** (`:11434` or `OLLAMA_HOST`) | Read-only `/api/ps` probe | **Automatic (0 setup)** |
| **LM Studio** (`:1234`) | Read-only `/api/v0/models` & `/v1/models` probe | **Automatic (0 setup)** (`IDLECREWS_LMSTUDIO_PORT` supported) |
| **KoboldCPP** (`:5001`) / **llama.cpp** (`:8080`) | Read-only localhost API probes | **Automatic (0 setup)** |
| **Cursor IDE** | Fail-open hook script [`examples/cursor_hook.py`](examples/cursor_hook.py) | **1 command:** `python examples/cursor_hook.py --install` *(use `python3` on macOS/Linux)* |
| **Aider / Custom Pipelines** | Local Webhook `POST http://127.0.0.1:47821/api/event` | See [`examples/webhook_examples.ps1`](examples/webhook_examples.ps1) & [`examples/webhook_examples.sh`](examples/webhook_examples.sh) |

> **Fail-Open Hook Guarantee:** Both `examples/claude_code_hook.py --install` and `examples/cursor_hook.py --install` (also available via `idlecrews --install-claude-hook` / `--install-cursor-hook` when pip-installed) wrap the hook in a fail-open command (`python -S -c ...`) so even if you move or delete the IdleCrews folder later, Claude Code and Cursor ALWAYS receive exit code `0` (and Cursor `before*` hooks emit `{"continue": true}` / `{"permission": "allow"}`) and are never interrupted. Remove anytime with `--uninstall` or `Uninstall_Cleanup.bat`.

### Webhook Payload Example (`POST /api/event`)
```bash
curl -X POST http://127.0.0.1:47821/api/event \
  -H "Content-Type: application/json" \
  -d '{"id":"my-agent-1","name":"Backend Agent","project":"API","activity":"coding","zone":"working","detail":"Refactoring auth","progress_pct":0.5}'
```
Supported `activity` values: `coding`, `terminal`, `reading`, `web`, `local_ai`, `generating`, `visual_qa`, `planning`, `thinking`, `commanding`, `communicating`, `waiting`, `idle`.
Supported `zone` values: `working`, `ready`. Optional fields: `parent_id` (spawns as a subagent behind its captain), `peer_to` & `peer_label` (triggers an animated peer message pulse). Sending a real event while in Demo Mode automatically wakes Live Mode (`"switched_to_live": true`).

---

## Streamer & OBS Browser Source Mode

Capture IdleCrews cleanly on YouTube (16:9), Twitch, or TikTok/Shorts/Reels (9:16) with **true 32-bit RGBA transparency**, full glows/shadows, and **zero UI chrome**:

1. Start IdleCrews (`Start_Overlay.bat` or `Start_Preview.bat`).
2. In OBS Studio, add a **Browser** source:
   - **URL:** `http://127.0.0.1:47821/?obs=1&fps=60&theme=dark` *(optional flags: `&lang=th`, `&theme=light`, `&orbit=0`, `&dim=0`, `&yaw=0`, `&pitch=0.74`, `&zoom=12.8`, `?clean=1`)*
   - **Width × Height:** `1280 × 720` (16:9) or `600 × 900` (9:16 vertical)
   - **Custom CSS:** Leave default transparent background.
3. For public streams, keep Privacy on **`🛡️ Safe`** (default — redacts personal topics/secrets while keeping Demo storytelling intact) or **`🕶️ Minimal`** (anonymizes all titles to `Crew #1` / `Project A`).

---

## Controls & Desktop Overlay Guide

- **Orbit 360°:** Left-drag anywhere on the 3D stage.
- **Zoom:** Mouse wheel / trackpad pinch-scroll.
- **Playful Reaction / Acknowledge:** Click any crew to make them hop & react; click a finished crew at the Center HUB to send them to rest in the Communal Lounge (and focus the matching AI window on Windows).
- **Custom Alias:** Double-click any crew to rename them in a clean inline modal.
- **Move Overlay (Windows):** Drag the top-left `⋮⋮ Move` pill, or **Right-Drag / Middle-Drag / Shift+Left-Drag** directly on the stage.
- **Quick Settings Menu:** Right-click the stage (or click `⚙️ Menu`) to toggle Mode, Demo Actions, Avatar Theme, Appearance (Auto/Dark/Light), Language, Auto-Park, Bouncy Dodge Mouse, Only on AI Apps, Click-Through, Size, Revoke Screen Scan, or **`✕ Exit`**.
- **Unlocking Click-Through:** **Left-click** the IdleCrews System Tray icon (check the `^` overflow arrow near the Windows clock) to immediately bring the overlay to the front and unlock Click-Through.
- **Catching Bouncy Dodge Mouse:** Hold **`Shift`** to pause dodging and grab/click the overlay.

---

## Privacy, Security & Win32 API Transparency

See **[SECURITY.md](SECURITY.md)** and **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for full technical details.

- **Localhost-only by default:** Binds strictly to `127.0.0.1:47821` (refuses non-loopback `--host` unless `--allow-lan` is explicitly passed). Protected against DNS Rebinding (`Host` header validation) and Cross-Site POST CSRF (`Origin`/`Referer`/`Sec-Fetch-Site` + `Content-Type: application/json` enforcement). Even with `--allow-lan`, `/api/privacy`, `/api/rename`, and `/api/overlay/*` remain strictly loopback-only.
- **Zero-Token Local Privacy Filter:** Starts in **`Safe`** mode by default — strips OS file paths, database URIs (`postgres://`, `mongodb+srv://`, `redis://`), IPv4 addresses, `host:port`, phone numbers, emails, API tokens (`sk-`, `sk_live_`, `whsec_`, `hf_`, `ghp_`, `gho_`, `npm_`, `glpat-`, `gsk_`, JWTs), and personal/financial keywords locally.
- **Win32 API Transparency (Windows Overlay Only — Inspectable Plain Python):**

| Windows API Used | Where | Exact Purpose & Scope |
| --- | --- | --- |
| `GetAsyncKeyState` (`VK_SHIFT`, mouse buttons) & `GetCursorPos` | `overlay_win.py` | Checks `VK_SHIFT` while Bouncy Dodge Mouse is active (so holding Shift catches the overlay), checks mouse button release (`VK_LBUTTON`/`RBUTTON`/`MBUTTON`) to recover stuck drags, and reads pointer coordinates for click-through hover cards & Dodge Mouse. Never logs keystrokes or reads typing keys. |
| `GetExtendedTcpTable` | `local_ai.py`, `examples/*_hook.py` | Lists listening local IPv4/IPv6 TCP ports in ~0.2 ms so closed ports skip HTTP probes instantly with zero lag. |
| `PIL.ImageGrab` (Opt-In Only) | `blank_finder.py` | **OFF by default.** Only runs after explicit user consent for Auto-Park / background-brightness sampling. Reads a tiny downscaled grayscale thumbnail in RAM (~5 ms), never writes images to disk, never uploads, and can be revoked anytime via **Quick Menu → `🔒 Revoke Scan`** or Tray. |
| `EnumWindows` / `psutil` | `overlay_win.py`, `blank_finder.py` | Finds supported AI host windows for "Only on AI Apps" / Auto-Park and manages IdleCrews's own isolated overlay Chromium profile PID cleanly on exit. |

- **App Data Location:** User settings, caches, logs, and the isolated overlay browser profile are stored outside the app folder:
  - **Windows:** `%LOCALAPPDATA%\IdleCrews\`
  - **macOS:** `~/Library/Application Support/IdleCrews/`
  - **Linux:** `~/.local/share/idlecrews/` (or `$XDG_DATA_HOME/idlecrews`)
  - Override anytime with `IDLECREWS_DATA_DIR=/path/to/dir`.
- **Debug Logs:** Detailed diagnostic JSONL traces are OFF by default; enable with `--debug` or `IDLECREWS_DEBUG=1`.

---

## Development & Tests

Run the zero-dependency unit test suite locally:
```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
Architecture overview: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** · Release history: **[CHANGELOG.md](CHANGELOG.md)**

---

## Troubleshooting & Uninstall

- **Overlay not visible on Windows:** Left-click the IdleCrews icon in the Windows System Tray (check the **`^`** overflow tray near the clock) to bring it to the front, unlock Click-Through, and rescue `Only on AI Apps`.
- **Port `47821` busy:** Overlay & preview modes automatically handle busy ports (`47822–47829` or open the running instance), or pass `--port 47900`.
- **Uninstall / Clean Removal (Windows):** Double-click **`Uninstall_Cleanup.bat`** to stop IdleCrews, remove any optional Antigravity / Claude Code / Cursor hooks, and optionally delete `%LOCALAPPDATA%\IdleCrews\`. Then delete the IdleCrews folder.
- **Uninstall (macOS / Linux):** Run `python3 examples/claude_code_hook.py --uninstall` / `python3 examples/cursor_hook.py --uninstall` (if enabled), `python3 src/idlecrews/sync_titles.py --uninstall-hook` (if enabled), and delete the IdleCrews folder plus `~/Library/Application Support/IdleCrews` (macOS) or `~/.local/share/idlecrews` (Linux).

---

## License

Licensed under the **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** — Copyright (c) 2026 **Gadzilla Channel**.

- Free to use, inspect, modify, and share (personal or workplace use).
- Any modified or redistributed build must remain open-source under **GPL-3.0** with original attribution intact.
- The **IdleCrews** name, branding, and channel assets remain the property of Gadzilla Channel and may not be used to impersonate official builds.
