# Changelog

All notable changes to **IdleCrews** are documented in this file.

## [Unreleased]

### Added
- **Zero-Config Real-Time Antigravity Metadata:** `AntigravityAdapter` now reads `<app_root>/annotations/<cid>.pbtxt` and `<app_root>/conversation_summaries.db` (read-only SQLite with WAL-aware stat caching and `immutable=1` fallback) directly on every poll for instant live session titles, workspace URIs, project IDs, and cold-started subagent parent links — even without `sync_titles.py` hooks.
- **Standalone `--uninstall-cleanup` CLI & Inno Setup Hooks:** `IdleCrews.exe --uninstall-cleanup` gracefully shuts down running instances and removes optional IDE hooks with zero external Python required; integrated directly into `packaging/IdleCrews.iss`.
- **Architecture Decision Records (`docs/DECISIONS.md`) & Platform Clarity (`README.md`, `README.th.md`):** Added append-only ADRs (`DEC-001`–`DEC-006`, including the 0-TCC macOS Manual Overlay + Homebrew Formula plan) linked from `docs/ARCHITECTURE.md`, and clarified macOS/Linux Browser Preview & OBS mode controls (`Ctrl+C` to stop) vs Windows Full Auto Desktop Overlay.
- **Crowded Lounge Flank Routing & Progressive Squeeze-Through (`ui/engine3d.js`, `ui/stage/crew_renderer.js`, `ui/i18n.js`):** Added outer-flank & front-promenade pathing for 1–9 resting crews plus tactile progressive squeeze-through (tummy-tuck shimmy + localized `😅 Excuse me~` bubble across all 5 languages) with monotonic progress tracking (`_wpBestDist`) so 12–18+ simultaneous loungers enter and exit cleanly with zero deadlocks.

### Security & Hardening
- **HTTP/1.1 Keep-Alive Smuggling & Malformed Body Guards (`server.py`):** Close keep-alive connections cleanly on early `POST` rejections (CSRF/413/415/400), reject `Transfer-Encoding` (`501`), duplicate/invalid `Content-Length` (`400`), incomplete reads (`400`), and `--allow-lan` unspecified wildcard targets (`0.0.0.0`/`::`); serve explicit MIME types on Windows so `.js` never fails under `X-Content-Type-Options: nosniff`.
- **Privacy Filter Hardening (`privacy.py`):** Eliminated quadratic ReDoS in `EMAIL_RE` / `HOST_PORT_RE`, closed Safe-mode passthrough bypasses, added CamelCase/plural sensitive-keyword normalization, enforced sensitive-project checks on subagents, added payment card / Thai national ID / `s3|gs|ssh|ws|wss` / macOS `/Applications/*.app` path redaction, and upgraded `_thai_safe_trim()` for emoji ZWJ/flag clusters and Thai tone+Sara Aa.
- **Local AI Probe Hardening (`local_ai.py`):** Disabled HTTP redirects (`_NoRedirectHandler`), closed `HTTPError` bodies, enforced hard monotonic read deadlines, fixed Win32 IPv6 listening port scanning, and handled unbracketed `OLLAMA_HOST=::`/`::1`.

### Fixed
- **Antigravity Adapter & Hooks (`antigravity.py`, `sync_titles.py`):** Fixed 156+ char `GENERIC` metadata header stripping, `step_index`-based out-of-order `GENERIC` matching, multi-send & cross-tick reply rollback, server-restart notice stale-subagent clearing, transient error cache poisoning, frozen EXE hook bundling/auto-launch, fail-open `set_antigravity_hook()` commands, macOS `/Applications/Antigravity.app/.../Electron` process matching in `ps -Ao`, and skipped auto-launching the GUI overlay from headless background bots invoking `agy.exe` (`pythonw.exe` / `wscript.exe` / service ancestors).
- **Claude Code / Codex / Webhook / Cursor Hooks & Cross-OS CLI:** Preserved Unicode line separators (`\u2028`/`\u2029`), ignored `<system-reminder>` XML blocks in turn tracking, guarded malformed non-int token fields, separated captain/subagent caps, fixed `pythonw.exe` hook wrapper rejection, eliminated `\"` inside `examples/cursor_hook.py`'s Windows `-c` wrapper so Cursor's PowerShell hook runner executes `beforeSubmitPrompt`/`beforeShellExecution`/`beforeMCPExecution` with zero `SyntaxError`, upgraded POSIX Claude Code & Cursor hook installers to shell-level fail-open wrappers (surviving deleted scripts and macOS `brew upgrade python`), added `nohup`-safe `SIGHUP` shutdown handling on macOS/Linux Terminal close (`__main__.py`), raised hook stdin limit to 4 MB, and preserved unrelated hooks inside shared matcher groups.
- **Windows Overlay, Blank Finder & Launchers:** Restored minimized windows before `SetWindowRgn`, installed `WM_QUERYENDSESSION`/`WM_ENDSESSION`/`WM_CLOSE` tray handlers (prevents Restart Manager / Inno Setup veto), assigned deterministic non-zero Win32 `NOTIFYICONDATAW.uID` values via `_FixedUidTrayIcon` (working around upstream `pystray`'s `hID` typo so Windows 11 never couples taskbar overflow visibility across unrelated Python `pythonw.exe` tray apps), fixed mixed-DPI startup bind ordering, flushed deferred `_style_dirty` after motion transitions, prevented Edge renderer/tab freezing after `SW_HIDE` (disabled `CalculateNativeWinOcclusion`/`msEdgeSleepingTabs`/background renderer throttling, emitted `SW_SHOWNOACTIVATE` + `RedrawWindow` on unhide, and auto-reconnected SSE on `visibilitychange`), clamped Smart Dodge candidates and bounce trajectories strictly inside the active monitor's work area (preventing adjacent-monitor and Taskbar bleed on 1:1 square overlays), upgraded Smart Dodge candidate scanning to high-res anti-aliased edge SATs (`_HI_EDGE_LUT`) + an adaptive `9x5` grid with clutter-first weights so cursor escapes detect crisp 12–16px IDE text on 1440p/4K monitors and land in genuinely clean pockets, added `AttachThreadInput` foreground focus + DisplayPort wake & Lock Screen unlock resilience, fixed `BlankPersistenceTracker` origin drift & oversized box guards, and hardened `.bat`/`.command`/`.sh` launchers.
- **3D Stage, UI & Static Web Demo:** Handled `needs_consent` and tokenless consent cleanly in `index.html`, fixed consent modal dodge pause & Escape layer stacking, stabilized `demo_static_shim.js` Lounge timestamps & nested telemetry schema, clamped long name/project pills & de-overlapped near top edge, dynamically sized single project islands & sorted captains by project, and disabled rim/huddle radial glows under Win32 chroma-key.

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
