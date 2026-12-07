# Changelog

All notable changes to **IdleCrews** are documented in this file.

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
