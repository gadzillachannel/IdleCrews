# IdleCrews Architecture Decision Records (ADRs)

This file is an append-only log of major architectural decisions, disproven assumptions (`[Correction]`), and time-bound constraints in IdleCrews. Do not overwrite past entries; if a decision changes, append a new `DEC-NNN` entry referencing the earlier record. Routine bug fixes, UI tweaks, and release notes belong in `git log` and `CHANGELOG.md`.

---

## DEC-001 (2026-12-07) — Canvas 2D + Chromium `--disable-gpu` + Win32 `LWA_COLORKEY` Instead of WebGL / Electron
- **Original Approach:** Render the 3D scene and transparent desktop overlay using WebGL/Three.js or GPU-composited Electron/WebView windows.
- **Decision:** Build a custom zero-build-step Canvas 2D isometric engine (`ui/engine3d.js`) and launch the Windows overlay with `--disable-gpu --disable-gpu-compositing --disable-direct-composition` paired with Win32 `LWA_COLORKEY` (`#010203`), while OBS mode (`?obs=1`) renders native 32-bit RGBA.
- **Rationale & Evidence:** Keeps IdleCrews VRAM usage near 0 MB so local GPU workloads (ComfyUI, Ollama, SD Forge, games) lose zero VRAM, while keeping frame draw time around 0.3–1.5 ms on CPU (`docs/ARCHITECTURE.md`, `src/idlecrews/overlay_win.py`, commit `43adb49`).
- **Revisit When:** Future visuals require true 3D PBR meshes/shaders beyond Canvas 2D, or a native desktop shell proves near-zero VRAM overhead without conflicting with DirectComposition.

## DEC-002 (2026-12-08) — [Correction] Read Antigravity Live Titles & Project IDs Directly from Local Storage Instead of Hook Env Vars
- **Original Approach:** Rely on `SessionStart` / `PreInvocation` hooks running `sync_titles.py` to read Language Server environment variables and call `ListConversations` into `config/session_titles_cache.json`.
- **Decision:** Read live titles and project IDs directly (read-only) from `<app_root>/annotations/<cid>.pbtxt` and `<app_root>/conversation_summaries.db` (`mode=ro`, WAL-aware cache, `immutable=1` fallback), retaining the hook cache strictly as a fallback.
- **Rationale & Evidence:** Live testing on Antigravity 2.0 confirmed that hook subprocesses do not receive Language Server connection env vars, causing stale or mismatched sidebar titles. Direct read-only inspection fixes live sync with zero user configuration (`src/idlecrews/adapters/antigravity.py`, commit `bc580a7`).
- **Revisit When:** Antigravity encrypts or changes the schema of `conversation_summaries.db` / `annotations/*.pbtxt`, or exposes an official stable local metadata API to hooks/extensions.

## DEC-003 (2026-12-08) — [Correction] Resolve Antigravity Project Grouping from `~/.gemini/config/projects/<pid>.json` Before Path Voting
- **Original Approach:** Assign sessions to project islands primarily by tallying repository paths referenced inside `transcript.jsonl` (`_vote_project_from_text`).
- **Decision:** Resolve the authoritative `project_id` via `~/.gemini/config/projects/<pid>.json` (`name` or `folderUri` basename) first, keep `outside-of-project` chats standalone, and demote transcript path voting strictly to fallback.
- **Rationale & Evidence:** Multi-repository testing showed that when a session belonging to one workspace inspects files in another repository via `read_file`, path voting overrides its true workspace and moves the character onto the wrong island (`src/idlecrews/adapters/antigravity.py`, commits `83c2215`, `dfaf504`).
- **Revisit When:** Antigravity relocates/removes `~/.gemini/config/projects/*.json` or introduces multi-root workspaces requiring multiple simultaneous project badges per session.

## DEC-004 (2026-12-08) — Deterministic Local Privacy Filter, Loopback-Only Server & Opt-In Screen Scan
- **Original Approach:** Consider optional LLM-based session summarization/redaction and enable automatic empty-space screen scanning (`blank_finder.py`) out of the box.
- **Decision:** Run all filename/topic redaction locally via deterministic rules with zero external or LLM calls (<0.1 ms), bind the HTTP/SSE server to `127.0.0.1` by default with Host/Origin/CSRF checks plus a per-launch secret (`secrets.compare_digest`) for privileged overlay actions, and keep screen scanning strictly opt-in and RAM-only.
- **Rationale & Evidence:** As a desktop companion reading local coding transcripts, avoiding cloud calls and unsolicited screen capture minimizes data-exposure risk, latency, and operating cost (`SECURITY.md`, `src/idlecrews/privacy.py`, `src/idlecrews/server.py`, `src/idlecrews/overlay_win.py`, commit `ad9f7a8`).
- **Revisit When:** Adding an explicitly opt-in local-only summarizer (e.g., Ollama/LM Studio) or introducing authenticated remote viewing beyond trusted-LAN `--allow-lan`.

## DEC-005 (2026-12-08) — Ship Unsigned Windows Binaries Pending SignPath Foundation Approval
- **Original Approach:** Block public Windows installer and executable releases until an open-source code-signing certificate is active to avoid Windows SmartScreen prompts.
- **Decision:** Publish unsigned `IdleCrews.exe` and `IdleCrews-v*-windows-setup.exe` builds alongside `SHA256SUMS.txt`, with an automated `sign-with-signpath` job already wired into `.github/workflows/release.yml` (gated on `vars.SIGNPATH_ENABLED == 'true'`).
- **Rationale & Evidence:** Avoids stalling public releases on external signing approval while keeping the release workflow ready to switch to signed artifacts with zero pipeline rewrites (`.github/workflows/release.yml`, `README.md`, commits `fd8b5a0`, `ad9f7a8`).
- **Revisit When:** SignPath Foundation approves the repository (enabling `SIGNPATH_ENABLED=true` and signing credentials in GitHub Actions) or another code-signing provider is adopted, at which point SmartScreen notes can be removed from `README.md` and `README.th.md`.

## DEC-006 (2026-12-09) — macOS Manual Overlay (0-TCC) + Homebrew Formula Instead of Full Auto Overlay / Unsigned Cask
- **Original Approach:** Port the full Windows Auto-Park / window-focusing overlay to macOS via `ScreenCaptureKit` and Accessibility APIs, or distribute an unsigned macOS `.app` / `.dmg` bundle via Homebrew Cask.
- **Decision:** Target a lightweight, single-file Swift `NSPanel` + `WKWebView` Manual Overlay (`NSApplication.setActivationPolicy(.accessory)` + `NSStatusItem` Menu Bar) requiring **zero macOS TCC privacy permissions** (manual drag/resize, size presets, Click-Through toggle, clean Quit), compiled locally with `swiftc` inside a Homebrew Formula (`brew install gadzillachannel/tap/idlecrews`) while keeping `IdleCrews-v*-source.zip` for non-Homebrew users and Linux.
- **Rationale & Evidence:** Without a paid Apple Developer ID (`$99/yr`), ad-hoc signed updates change `CDHash` and break Screen Recording / Accessibility TCC grants on every upgrade, macOS 15+ re-prompts Screen Recording periodically, and Homebrew Cask attaches `com.apple.quarantine` to unsigned `.app` bundles. A 0-TCC Homebrew Formula builds native `arm64`/`x86_64` binaries with zero Gatekeeper friction and clean `brew upgrade` lifecycle, while live testing on macOS confirmed the Python backend runs at ~32 MB RAM and <0.3% CPU out of the box.
- **Revisit When:** The project adopts a paid Apple Developer ID notarization pipeline or users overwhelmingly request opt-in macOS Auto-Park despite recurring Screen Recording permissions.
