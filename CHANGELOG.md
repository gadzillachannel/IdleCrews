# Changelog

All notable changes to **IdleCrews** are documented in this file.

## [1.0.2] - 2026-12-08

### Fixed
- **Authoritative Antigravity Project Names (`~/.gemini/config/projects/<id>.json`):** Resolve each conversation's workspace name directly from Antigravity's official project registry (`name` field, with `folderUri` basename fallback) before falling back to transcript path voting, preventing sessions from jumping onto another project's island when reading files across repositories.
- **Parallel Cross-Session Transcript Reads:** Scan every `read_file` / `view_file` tool call in a parallel `PLANNER_RESPONSE` turn (with per-turn deduplication) instead of only inspecting the last tool call, so `ask_live` / `ask_archive` pulses always fire reliably.
- **Rejected `send_message` Rollback (No Fake Huddles):** Track 1-to-1 `GENERIC` step results and cancel fake `consulting_peer_id` / `answering_peer_id` / speculative target wake-ups whenever Antigravity returns a step error (such as `cross-project messaging is not allowed`), including both same-tick and cross-tick rollbacks and mixed parallel broadcasts.

## [1.0.1] - 2026-12-08

### Added
- **Standalone Windows `.exe` & Per-User Installer:** Automated GitHub Actions release pipeline (`release.yml`) producing zero-Python `IdleCrews-v*-windows-setup.exe` (no Admin UAC required) and `IdleCrews-v*-windows-portable.zip` with `SHA256SUMS.txt` and SignPath Foundation signing hook.
- **Zero-Backend Interactive Web Demo:** Live GitHub Pages demo (`https://gadzillachannel.github.io/IdleCrews/`) with favicon, social preview card (`og:image`), all 7 interactive Demo buttons, 5-language support, and mobile layout.
- **Real Antigravity Project Grouping:** `sync_titles.py` now persists official `metadata.projectId` to `config/session_projects_cache.json` so `outside-of-project` chats stand independently instead of merging onto mentioned project pads, while sibling conversations sharing a real project UUID cluster accurately.

### Fixed
- **Antigravity Title Sync Timeout & Chunked Parser:** Raised detached `sync_titles.py` timeout from `1.5s` to `15s` with proper HTTP/1.1 chunk-frame completion detection so large conversation lists sync reliably.
- **Frozen Windows `--preview` Mode Exit:** Added a lightweight System Tray icon (`Open IdleCrews in Browser` / `Exit IdleCrews`) when running `IdleCrews.exe --preview` so closing the browser tab never leaves an unkillable background process.
- **Cross-Platform Path & Launcher Fixes:** Normalized Windows `\` paths in Claude Code / Codex CLI adapters on macOS/Linux, fixed shared browser profile tail-bleed in `antigravity.py`, preserved user `PATH` priority in `Start_Mac.command`, and documented `VK_SHIFT` accurately in `SECURITY.md`.

## [1.0.0] - 2026-12-07

### Added
- **Multi-Tool Zero-Config Auto-Detection:**
  - Native read-only incremental JSONL tailers for **Antigravity IDE**, **Claude Code** (`~/.claude/projects/*/*.jsonl` & `*/subagents/*.jsonl`), and **OpenAI Codex CLI** (`~/.codex/sessions/**/*.jsonl`).
  - Automatic read-only localhost detection for **ComfyUI** (Portable `:8188` & Desktop `:8000`, 4 MB queue cap, model hints, queue badge, standby crew), **Automatic1111 / SD WebUI Forge** (`:7860` with live `%` & step counters), **Ollama** (`:11434`), **LM Studio** (`:1234`), **KoboldCPP** (`:5001`), and **llama.cpp** (`:8080`).
  - One-command fail-open hook installers (`--install-claude-hook`, `--install-cursor-hook`, plus `--uninstall-*`) with sub-20 ms Win32 closed-port pre-check.
  - Read-only `GET /api/detected-tools` endpoint and interactive **Connect AI Tool** + **⚡ Send Test Crew** panel on the onboarding card.
- **OBS & Video Launch Mode:**
  - Dedicated `?obs=1` / `?clean=1` & `?fps=60` mode with true 32-bit RGBA transparency, zero UI chrome, full glows & soft shadows, and flicker-free early theme/class boot.
  - Responsive canvas typography scaling and 9:16 portrait camera/badge clamping for YouTube (16:9) & TikTok/Reels/Shorts (9:16).
- **Desktop Overlay & UX Polish:**
  - Reordered Quick Menu with above-the-fold Mode, Demo Actions, Avatar Themes, Appearance, Language, conditional `🔒 Revoke Scan`, and **`✕ Exit`** button.
  - 1-row language bar (`EN · ไทย · 日本語 · 中文 · 한국어`) directly on the empty-state onboarding card.
  - Themed inline Rename modal replacing native browser `window.prompt`.
  - Background brightness perimeter sampling (`parked_luma`) so `Auto` theme follows the actual window beneath the overlay.
  - Full Thai manual (`README.th.md`), unit test suite (`tests/`), GitHub Actions cross-OS CI (`.github/workflows/ci.yml`), and hero showcase assets (`docs/assets/`).
- **Security & Hardening:**
  - Strict `_overlay_token` enforcement (`secrets.compare_digest`, HTTP 403), loopback-only gating on `/api/privacy`, `/api/rename` & `/api/overlay/*`, debug-gated `win_diag`, and expanded privacy redaction (DB URIs, IPv4, `host:port`, phone numbers, `sk_live_`/`whsec_`/`hf_`/`npm_`/`glpat-`/`gsk_` tokens, Thai Sara Am `ำ` grapheme-safe truncation).
  - Unextracted-ZIP guard and non-ASCII Windows username safety in `Start_Overlay.bat` / `Start_Preview.bat`.
