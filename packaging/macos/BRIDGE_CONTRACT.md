# macOS Manual Overlay (`overlay_mac.swift`) — Bridge Contract

This document defines the interface between the Python backend (`src/idlecrews/__main__.py`), the web UI (`ui/index.html`), and the single-file native Swift shell (`packaging/macos/overlay_mac.swift`) described in [`DEC-006`](../../docs/DECISIONS.md).

## Design Invariants (Zero TCC Permissions)

- **Zero macOS privacy prompts:** Must NOT call Screen Recording (`CGWindowListCreateImage` / `ScreenCaptureKit`) or Accessibility (`AXUIElement` / global `CGEventTap`).
- **Menu Bar accessory app:** Call `NSApplication.shared.setActivationPolicy(.accessory)` so the overlay never adds a Dock icon or steals focus on launch.
- **Native 32-bit RGBA transparency:** Use borderless transparent `NSPanel` (`isOpaque = false`, `backgroundColor = .clear`, `level = .floating`, `acceptsMouseMovedEvents = true`, `collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]`) with `WKWebView` configured via `webView.setValue(false, forKey: "drawsBackground")`. (`acceptsMouseMovedEvents = true` ensures CSS `:hover` reveals the top-left `⋮⋮ Move` / `⚙️ Menu` dock and bottom-right resize grip even while the user's IDE remains the focused key window.)
- **Optional embedded `Info.plist` for bare `swiftc` binaries:** If macOS enforces ATS or displays an unnamed helper process, link a minimal plist via `-Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker packaging/macos/Info.plist` (`LSUIElement=true`, `NSAllowsLocalNetworking=true`) while still shipping a single Formula binary (no `.app` Cask quarantine).

## 1. CLI Arguments (`__main__.py` → `idlecrews-mac-overlay`)

`idlecrews` invokes the compiled helper binary as:

```text
idlecrews-mac-overlay \
  --url http://127.0.0.1:<port>/?overlay=1&mac=1 \
  --port <port> \
  --server-pid <pid> \
  --data-dir <app-data-dir>
```

Also support `--version` (prints version and exits `0`) for `brew test`.

### Lifecycle & Orphan Prevention

- Watch `--server-pid` (e.g., `DispatchSource.makeProcessSource(identifier: serverPid, eventMask: .exit)` or periodic `kill(pid, 0)`) and terminate cleanly if the Python parent exits.
- When the user clicks **Quit IdleCrews** (Menu Bar or Quick Menu `✕ Exit`), exit cleanly (`NSApp.terminate(nil)`) — the Python launcher immediately stops `IdleCrewsServer` when the helper process exits, and Quick Menu `✕ Exit` also calls `POST /api/overlay/shutdown`.

## 2. JS → Swift Bridge (`window.webkit.messageHandlers.idlecrewsOverlay`)

Register a `WKScriptMessageHandler` named **`idlecrewsOverlay`** on `WKUserContentController`. All coordinates (`dx`, `dy`, `dw`, `dh`, `width`, `height`) are in CSS / Cocoa logical points (1x points, not Retina 2x pixels).

| `type` | Payload Fields | Swift Action |
| --- | --- | --- |
| `"drag"` | `phase: "start" \| "move" \| "end"`, `dx`, `dy`, `button?`, `source?`, `done?`, `seq?` | On `"move"`, translate `panel.frame.origin` by `(origin.x + dx, origin.y - dy)` (AppKit Y is bottom-up). On `"end"`, clamp onto visible screen frame and save `config/overlay_mac.json`. |
| `"resize"` | `phase: "start" \| "move" \| "end"`, `dw`, `dh`, `done?`, `seq?` | Keep top-left corner anchored: `newW = clamp(w + dw, 320, 1280)`, `newH = clamp(h + dh, 240, 960)`, adjust `origin.y -= (newH - oldH)`. Save on `"end"`. |
| `"set_click_through"` | `enabled: Bool` | Set `panel.ignoresMouseEvents = enabled` and update Menu Bar checkmark. |
| `"set_only_on_ai_apps"` | `enabled: Bool` | Enable/disable 0-TCC **Only on AI Apps** auto-hide via `NSWorkspace.didActivateApplicationNotification` and persist to `overlay_mac.json`. |
| `"set_dodge_cursor"` | `enabled: Bool` | Enable/disable 0-TCC **Bouncy-Ball Dodge Mouse** (`NSEvent.mouseLocation` + `NSScreen.visibleFrame`, multi-hop parabola + `recentDodgeSpots` + `bounce` FX) and persist to `overlay_mac.json`. |
| `"set_menu_open"` | `open: Bool` | Pause Dodge Mouse while Quick Menu, Telemetry Drawer, or Rename Crew modal is open (and re-evaluate `Only on AI Apps` when closed). |
| `"focus_app"` | `source: String`, `tool?: String` | Activate matching running AI/dev app via `NSRunningApplication.activate(options: [])` with zero-TCC `NSWorkspace.shared.openApplication` fallback on macOS 14+ (app-level activation only). |
| `"set_size_preset"` | `preset: "compact" \| "medium" \| "large"`, `width`, `height` | Resize panel to `(width, height)` keeping top-left anchored (clamped on screen) and persist `config/overlay_mac.json`. |
| `"open_preview"` | — | Open `http://127.0.0.1:<port>/` in default browser via `NSWorkspace.shared.open`. |
| `"open_logs"` | — | Reveal `<data-dir>/logs` in Finder via `NSWorkspace.shared.open`. |
| `"quit"` | — | Exit cleanly (`NSApp.terminate(nil)`). |

*(Note: `ui/index.html` also falls back to `window.webkit.messageHandlers.idlecrewsDrag` for `type === "drag"` if only the drag handler is registered.)*

## 3. Swift → JS Sync (`window.__idlecrewsMacSync`)

Whenever the user toggles **Click-Through**, **Only on AI Apps**, or **Dodge Mouse**, picks a **Size Preset**, or chooses **Reset Position** from the macOS Menu Bar (`NSStatusItem`), call:

```javascript
window.__idlecrewsMacSync && window.__idlecrewsMacSync({
  click_through: true,
  only_on_ai_apps: false,
  dodge_cursor: false,
  width: 660,
  height: 480
  // optional: close_menus: true (sent when hiding panel to keep DOM panels & Swift pause state aligned)
  // optional: bounce: { kind: "launch"|"floor"|"ceil", vx, vy, amp } (triggers 3D stage squash/tilt FX)
  // optional: pointer: { inside: true|false, x, y } (forwards Click-Through cursor to 3D hover cards)
});
```

This keeps the in-overlay Quick Menu toggles, size readout, `body.click-through` hover suppression, bouncy-ball 3D squash/tilt FX, and Click-Through 3D hover cards synchronized in real time.

## 4. Persistence (`<data-dir>/config/overlay_mac.json`)

Persist user-chosen window geometry and 0-TCC preferences atomically (`x`, `y`, `width`, `height`, `onlyOnAiApps`, `dodgeCursor`), clamping back into `NSScreen.main?.visibleFrame` on startup if external monitors were unplugged.
