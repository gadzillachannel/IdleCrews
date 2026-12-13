// SPDX-License-Identifier: GPL-3.0-or-later
// Single-file zero-TCC macOS Manual Overlay shell for IdleCrews.
// Implements packaging/macos/BRIDGE_CONTRACT.md & docs/DECISIONS.md (DEC-006):
//   - Zero macOS TCC privacy permissions (no Screen Recording, no Accessibility, no global hooks).
//   - Accessory Menu Bar app (NSApplication.setActivationPolicy(.accessory), no Dock icon).
//   - Native 32-bit RGBA transparent borderless floating NSPanel + WKWebView.
//   - Manual drag, corner resize, size presets, Click-Through toggle, atomic geometry persistence,
//     parent-PID watchdog, and clean shutdown with zero orphan processes.

import AppKit
import Foundation
import WebKit

private let kFallbackVersion = "1.0.2"
private let kMinWidth: CGFloat = 320
private let kMaxWidth: CGFloat = 1280
private let kMinHeight: CGFloat = 240
private let kMaxHeight: CGFloat = 960
private let kDefaultWidth: CGFloat = 660
private let kDefaultHeight: CGFloat = 480
private let kEdgeMargin: CGFloat = 24
private let kMaxDeltaPerEvent: CGFloat = 4000

private struct SizePreset {
    let key: String
    let label: String
    let width: CGFloat
    let height: CGFloat
}

private let kSizePresets: [SizePreset] = [
    SizePreset(key: "compact", label: "Compact (480 × 360)", width: 480, height: 360),
    SizePreset(key: "medium", label: "Medium (660 × 480)", width: 660, height: 480),
    SizePreset(key: "large", label: "Large (840 × 610)", width: 840, height: 610),
]

private func resolvedAppVersion() -> String {
    if let plistVer = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
        let trimmed = plistVer.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty && trimmed != "__VERSION__" {
            return trimmed
        }
    }
    return kFallbackVersion
}

private func isLoopbackHost(_ host: String?) -> Bool {
    guard let raw = host?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !raw.isEmpty else {
        return false
    }
    let clean = raw.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
    return clean == "127.0.0.1" || clean == "localhost" || clean == "::1"
}

private struct LaunchConfig {
    let url: URL
    let port: Int
    let serverPid: pid_t?
    let dataDir: URL
    let smokeExitAfterMs: Int?
}

private func printUsage() {
    let text = """
    Usage: idlecrews-mac-overlay --url <loopback-url> --port <port> [--server-pid <pid>] [--data-dir <dir>]
           idlecrews-mac-overlay --version
    """
    FileHandle.standardOutput.write(Data((text + "\n").utf8))
}

private func parseLaunchConfig(arguments: [String]) -> LaunchConfig? {
    var urlString: String?
    var portArg: Int?
    var serverPidArg: pid_t?
    var dataDirArg: String?
    var smokeExitMs: Int?

    var i = 1
    while i < arguments.count {
        let arg = arguments[i]
        switch arg {
        case "--version", "-V":
            FileHandle.standardOutput.write(Data("idlecrews-mac-overlay \(resolvedAppVersion())\n".utf8))
            exit(0)
        case "--help", "-h":
            printUsage()
            exit(0)
        case "--url":
            guard i + 1 < arguments.count else { return nil }
            urlString = arguments[i + 1]
            i += 2
        case "--port":
            guard i + 1 < arguments.count, let parsed = Int(arguments[i + 1]), (1...65535).contains(parsed) else {
                return nil
            }
            portArg = parsed
            i += 2
        case "--server-pid":
            guard i + 1 < arguments.count, let parsed = Int32(arguments[i + 1]), parsed > 0 else {
                return nil
            }
            serverPidArg = pid_t(parsed)
            i += 2
        case "--data-dir":
            guard i + 1 < arguments.count else { return nil }
            dataDirArg = arguments[i + 1]
            i += 2
        case "--smoke-exit-ms":
            guard i + 1 < arguments.count, let parsed = Int(arguments[i + 1]), parsed > 0 else {
                return nil
            }
            smokeExitMs = parsed
            i += 2
        default:
            i += 1
        }
    }

    let resolvedURL: URL
    if let raw = urlString {
        guard let parsed = URL(string: raw),
              let scheme = parsed.scheme?.lowercased(), (scheme == "http" || scheme == "https"),
              isLoopbackHost(parsed.host) else {
            FileHandle.standardError.write(
                Data("idlecrews-mac-overlay: refusing non-loopback or invalid --url.\n".utf8)
            )
            return nil
        }
        resolvedURL = parsed
    } else if let p = portArg, let fallback = URL(string: "http://127.0.0.1:\(p)/?overlay=1&mac=1") {
        resolvedURL = fallback
    } else {
        FileHandle.standardError.write(
            Data("idlecrews-mac-overlay: a valid loopback --url or --port is required.\n".utf8)
        )
        return nil
    }

    let resolvedPort = portArg ?? resolvedURL.port ?? 47821
    guard (1...65535).contains(resolvedPort) else { return nil }

    let resolvedDataDir: URL
    if let rawDir = dataDirArg?.trimmingCharacters(in: .whitespacesAndNewlines), !rawDir.isEmpty {
        let expanded = (rawDir as NSString).expandingTildeInPath
        resolvedDataDir = URL(fileURLWithPath: expanded, isDirectory: true)
    } else {
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support", isDirectory: true)
        resolvedDataDir = appSupport.appendingPathComponent("IdleCrews", isDirectory: true)
    }

    return LaunchConfig(
        url: resolvedURL,
        port: resolvedPort,
        serverPid: serverPidArg,
        dataDir: resolvedDataDir,
        smokeExitAfterMs: smokeExitMs
    )
}

private struct PersistedGeometry: Codable {
    var x: Double
    var y: Double
    var width: Double
    var height: Double
}

private final class WeakScriptMessageHandler: NSObject, WKScriptMessageHandler {
    private weak var target: WKScriptMessageHandler?

    init(_ target: WKScriptMessageHandler) {
        self.target = target
        super.init()
    }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

private final class OverlayPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

private final class HoverTrackingView: NSView {
    var onHoverChange: ((Bool) -> Void)?
    private var hoverTrackingArea: NSTrackingArea?

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = hoverTrackingArea {
            removeTrackingArea(existing)
        }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        hoverTrackingArea = area
    }

    override func mouseEntered(with event: NSEvent) {
        super.mouseEntered(with: event)
        onHoverChange?(true)
    }

    override func mouseExited(with event: NSEvent) {
        super.mouseExited(with: event)
        onHoverChange?(false)
    }
}

private final class OverlayWebView: WKWebView {
    override var isOpaque: Bool { false }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        true
    }

    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        // Keep the overlay clean: strip WebKit's Reload/Back/Forward items so right-clicks never
        // reload the stage out from under the user.
        menu.items = menu.items.filter { item in
            let title = item.title.lowercased()
            return title == "cut" || title == "copy" || title == "paste" || title == "select all"
        }
        super.willOpenMenu(menu, with: event)
    }
}

private final class MacOverlayAppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate {
    private let config: LaunchConfig
    private var panel: OverlayPanel!
    private var containerView: HoverTrackingView!
    private var webView: OverlayWebView!
    private var statusItem: NSStatusItem!

    private var toggleVisibilityMenuItem: NSMenuItem!
    private var clickThroughMenuItem: NSMenuItem!
    private var presetMenuItems: [String: NSMenuItem] = [:]

    private var isClickThrough = false
    private var isOverlayVisible = true
    private var pageLoaded = false
    private var loadRetryCount = 0
    private var isShuttingDown = false

    private var parentExitSource: DispatchSourceProcess?
    private var parentPollTimer: Timer?
    private var sigIntSource: DispatchSourceSignal?
    private var sigTermSource: DispatchSourceSignal?
    private var smokeTimer: Timer?

    private var configFileURL: URL {
        config.dataDir
            .appendingPathComponent("config", isDirectory: true)
            .appendingPathComponent("overlay_mac.json", isDirectory: false)
    }

    init(config: LaunchConfig) {
        self.config = config
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)

        setupSignalHandlers()
        setupParentWatchdog()
        setupWindowAndWebView()
        setupMenuBar()

        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleScreenParametersChanged),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )

        loadOverlayPage()
        panel.orderFrontRegardless()
        isOverlayVisible = true
        updateMenuState()

        if let exitMs = config.smokeExitAfterMs {
            smokeTimer = Timer.scheduledTimer(withTimeInterval: Double(exitMs) / 1000.0, repeats: false) { [weak self] _ in
                self?.requestCleanShutdown()
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        cleanupResources()
    }

    // MARK: - Window & WKWebView Setup

    private func setupWindowAndWebView() {
        let initialFrame = loadOrDefaultFrame()

        let p = OverlayPanel(
            contentRect: initialFrame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isMovableByWindowBackground = false
        p.acceptsMouseMovedEvents = true
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.ignoresMouseEvents = false

        let container = HoverTrackingView(frame: NSRect(origin: .zero, size: initialFrame.size))
        container.autoresizingMask = [.width, .height]
        container.wantsLayer = true
        container.layer?.backgroundColor = NSColor.clear.cgColor
        container.onHoverChange = { [weak self] hovered in
            self?.handleHoverChange(hovered)
        }

        let contentController = WKUserContentController()
        let handlerProxy = WeakScriptMessageHandler(self)
        contentController.add(handlerProxy, name: "idlecrewsOverlay")
        contentController.add(handlerProxy, name: "idlecrewsDrag")

        let webConfig = WKWebViewConfiguration()
        webConfig.userContentController = contentController
        webConfig.preferences.javaScriptCanOpenWindowsAutomatically = false

        let wv = OverlayWebView(frame: container.bounds, configuration: webConfig)
        wv.autoresizingMask = [.width, .height]
        wv.navigationDelegate = self
        wv.uiDelegate = self
        wv.setValue(false, forKey: "drawsBackground")
        wv.wantsLayer = true
        wv.layer?.backgroundColor = NSColor.clear.cgColor
        if #available(macOS 12.0, *) {
            wv.underPageBackgroundColor = .clear
        }

        container.addSubview(wv)
        p.contentView = container

        self.panel = p
        self.containerView = container
        self.webView = wv
    }

    private func loadOverlayPage() {
        let req = URLRequest(
            url: config.url,
            cachePolicy: .reloadIgnoringLocalCacheData,
            timeoutInterval: 10
        )
        webView.load(req)
    }

    // MARK: - Menu Bar (NSStatusItem)

    private func setupMenuBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let btn = statusItem.button {
            btn.image = makeStatusBarIcon()
            btn.image?.isTemplate = true
            btn.toolTip = "IdleCrews"
        }

        let menu = NSMenu()

        let header = NSMenuItem(title: "IdleCrews v\(resolvedAppVersion())", action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())

        toggleVisibilityMenuItem = NSMenuItem(
            title: "Hide Overlay",
            action: #selector(menuToggleVisibility),
            keyEquivalent: ""
        )
        toggleVisibilityMenuItem.target = self
        menu.addItem(toggleVisibilityMenuItem)

        clickThroughMenuItem = NSMenuItem(
            title: "Click-Through (Ignore Mouse)",
            action: #selector(menuToggleClickThrough),
            keyEquivalent: ""
        )
        clickThroughMenuItem.target = self
        menu.addItem(clickThroughMenuItem)

        menu.addItem(.separator())

        let sizeSubmenu = NSMenu()
        for preset in kSizePresets {
            let item = NSMenuItem(
                title: preset.label,
                action: #selector(menuSelectSizePreset(_:)),
                keyEquivalent: ""
            )
            item.target = self
            item.representedObject = preset.key
            sizeSubmenu.addItem(item)
            presetMenuItems[preset.key] = item
        }
        let sizeMenuRoot = NSMenuItem(title: "Overlay Size", action: nil, keyEquivalent: "")
        sizeMenuRoot.submenu = sizeSubmenu
        menu.addItem(sizeMenuRoot)

        let resetItem = NSMenuItem(
            title: "Reset Position",
            action: #selector(menuResetPosition),
            keyEquivalent: ""
        )
        resetItem.target = self
        menu.addItem(resetItem)

        menu.addItem(.separator())

        let openBrowserItem = NSMenuItem(
            title: "Open in Browser",
            action: #selector(menuOpenPreview),
            keyEquivalent: ""
        )
        openBrowserItem.target = self
        menu.addItem(openBrowserItem)

        let openLogsItem = NSMenuItem(
            title: "Open Logs Folder",
            action: #selector(menuOpenLogs),
            keyEquivalent: ""
        )
        openLogsItem.target = self
        menu.addItem(openLogsItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(
            title: "Quit IdleCrews",
            action: #selector(menuQuit),
            keyEquivalent: "q"
        )
        quitItem.target = self
        menu.addItem(quitItem)

        statusItem.menu = menu
    }

    private func makeStatusBarIcon() -> NSImage {
        let size = NSSize(width: 18, height: 18)
        let img = NSImage(size: size, flipped: false) { rect in
            let strokeColor = NSColor.black
            strokeColor.setStroke()
            strokeColor.setFill()

            // Outer diorama ring
            let ring = NSBezierPath(ovalIn: rect.insetBy(dx: 2.2, dy: 2.2))
            ring.lineWidth = 1.65
            ring.stroke()

            // Center crew core orb
            let core = NSBezierPath(ovalIn: NSRect(x: 6.4, y: 6.4, width: 5.2, height: 5.2))
            core.fill()

            // Tiny satellite node at top-right rim
            let sat = NSBezierPath(ovalIn: NSRect(x: 12.6, y: 12.6, width: 2.8, height: 2.8))
            sat.fill()
            return true
        }
        img.isTemplate = true
        return img
    }

    private func updateMenuState() {
        toggleVisibilityMenuItem?.title = isOverlayVisible ? "Hide Overlay" : "Show Overlay"
        clickThroughMenuItem?.state = isClickThrough ? .on : .off
        statusItem?.button?.toolTip = isClickThrough ? "IdleCrews (Click-Through ON)" : "IdleCrews"

        let w = Int(round(panel.frame.width))
        for (key, item) in presetMenuItems {
            let active: Bool
            switch key {
            case "compact": active = w <= 500
            case "medium": active = w > 500 && w <= 720
            case "large": active = w > 720
            default: active = false
            }
            item.state = active ? .on : .off
        }
    }

    // MARK: - Menu Actions

    @objc private func menuToggleVisibility() {
        if isOverlayVisible {
            panel.orderOut(nil)
            isOverlayVisible = false
        } else {
            let clamped = clampFrameToVisibleScreen(panel.frame, preferCurrentScreen: true)
            panel.setFrame(clamped, display: true)
            panel.orderFrontRegardless()
            isOverlayVisible = true
        }
        updateMenuState()
    }

    @objc private func menuToggleClickThrough() {
        setClickThrough(!isClickThrough, syncToJS: true)
    }

    @objc private func menuSelectSizePreset(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String,
              let preset = kSizePresets.first(where: { $0.key == key }) else {
            return
        }
        applySizePreset(width: preset.width, height: preset.height, syncToJS: true)
    }

    @objc private func menuResetPosition() {
        let currentSize = panel.frame.size
        let frame = defaultFrame(width: currentSize.width, height: currentSize.height)
        panel.setFrame(frame, display: true)
        if !isOverlayVisible {
            panel.orderFrontRegardless()
            isOverlayVisible = true
        }
        persistGeometry(frame)
        updateMenuState()
        syncJSState()
    }

    @objc private func menuOpenPreview() {
        openPreviewInBrowser()
    }

    @objc private func menuOpenLogs() {
        openLogsInFinder()
    }

    @objc private func menuQuit() {
        requestCleanShutdown()
    }

    // MARK: - Hover, Click-Through, Geometry & JS Sync

    private func handleHoverChange(_ hovered: Bool) {
        guard pageLoaded else { return }
        let shouldHover = hovered && !isClickThrough
        let js = shouldHover
            ? "document.body && document.body.classList.add('overlay-hovered');"
            : "document.body && document.body.classList.remove('overlay-hovered');"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func setClickThrough(_ enabled: Bool, syncToJS: Bool) {
        isClickThrough = enabled
        panel.ignoresMouseEvents = enabled
        if enabled && pageLoaded {
            webView.evaluateJavaScript(
                "document.body && document.body.classList.remove('overlay-hovered');",
                completionHandler: nil
            )
        }
        updateMenuState()
        if syncToJS {
            syncJSState()
        }
    }

    private func applySizePreset(width: CGFloat, height: CGFloat, syncToJS: Bool) {
        let clampedW = min(max(width, kMinWidth), kMaxWidth)
        let clampedH = min(max(height, kMinHeight), kMaxHeight)
        let oldFrame = panel.frame
        let newOriginY = oldFrame.origin.y - (clampedH - oldFrame.height)
        let candidate = NSRect(x: oldFrame.origin.x, y: newOriginY, width: clampedW, height: clampedH)
        let finalFrame = clampFrameToVisibleScreen(candidate, preferCurrentScreen: true)
        panel.setFrame(finalFrame, display: true)
        persistGeometry(finalFrame)
        updateMenuState()
        if syncToJS {
            syncJSState()
        }
    }

    private func syncJSState() {
        guard pageLoaded else { return }
        let w = Int(round(panel.frame.width))
        let h = Int(round(panel.frame.height))
        let ct = isClickThrough ? "true" : "false"
        let js = "window.__idlecrewsMacSync && window.__idlecrewsMacSync({ click_through: \(ct), width: \(w), height: \(h) });"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    private func openPreviewInBrowser() {
        let host = config.url.host ?? "127.0.0.1"
        let hostFmt = host.contains(":") && !host.hasPrefix("[") ? "[\(host)]" : host
        if let previewURL = URL(string: "http://\(hostFmt):\(config.port)/"), isLoopbackHost(previewURL.host) {
            NSWorkspace.shared.open(previewURL)
        }
    }

    private func openLogsInFinder() {
        let logsDir = config.dataDir.appendingPathComponent("logs", isDirectory: true)
        let fm = FileManager.default
        if !fm.fileExists(atPath: logsDir.path) {
            try? fm.createDirectory(at: logsDir, withIntermediateDirectories: true)
        }
        let target = fm.fileExists(atPath: logsDir.path) ? logsDir : config.dataDir
        NSWorkspace.shared.open(target)
    }

    // MARK: - Geometry Persistence & Multi-Monitor Clamping

    private func primaryVisibleFrame() -> NSRect {
        if let screen = NSScreen.main ?? NSScreen.screens.first {
            return screen.visibleFrame
        }
        return NSRect(x: 0, y: 0, width: 1440, height: 900)
    }

    private func defaultFrame(width: CGFloat = kDefaultWidth, height: CGFloat = kDefaultHeight) -> NSRect {
        let vis = primaryVisibleFrame()
        let w = min(max(width, kMinWidth), min(kMaxWidth, vis.width))
        let h = min(max(height, kMinHeight), min(kMaxHeight, vis.height))
        let x = vis.maxX - w - kEdgeMargin
        let y = vis.minY + kEdgeMargin
        return clampFrameToVisibleScreen(NSRect(x: x, y: y, width: w, height: h), preferCurrentScreen: false)
    }

    private func bestScreenVisibleFrame(for frame: NSRect, preferCurrentScreen: Bool) -> NSRect {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return primaryVisibleFrame() }

        var bestArea: CGFloat = 0
        var bestVis: NSRect?
        for screen in screens {
            let vis = screen.visibleFrame
            let inter = vis.intersection(frame)
            if !inter.isNull {
                let area = inter.width * inter.height
                if area > bestArea {
                    bestArea = area
                    bestVis = vis
                }
            }
        }
        if let found = bestVis {
            return found
        }

        if preferCurrentScreen {
            let center = NSPoint(x: frame.midX, y: frame.midY)
            var nearestDist = CGFloat.greatestFiniteMagnitude
            var nearestVis = primaryVisibleFrame()
            for screen in screens {
                let vis = screen.visibleFrame
                let cx = min(max(center.x, vis.minX), vis.maxX)
                let cy = min(max(center.y, vis.minY), vis.maxY)
                let dist = hypot(center.x - cx, center.y - cy)
                if dist < nearestDist {
                    nearestDist = dist
                    nearestVis = vis
                }
            }
            return nearestVis
        }

        return primaryVisibleFrame()
    }

    private func clampFrameToVisibleScreen(_ raw: NSRect, preferCurrentScreen: Bool) -> NSRect {
        let vis = bestScreenVisibleFrame(for: raw, preferCurrentScreen: preferCurrentScreen)
        let w = min(max(raw.width, kMinWidth), min(kMaxWidth, vis.width))
        let h = min(max(raw.height, kMinHeight), min(kMaxHeight, vis.height))
        let x = min(max(raw.origin.x, vis.minX), vis.maxX - w)
        let y = min(max(raw.origin.y, vis.minY), vis.maxY - h)
        return NSRect(x: round(x), y: round(y), width: round(w), height: round(h))
    }

    private func loadOrDefaultFrame() -> NSRect {
        guard let data = try? Data(contentsOf: configFileURL),
              let saved = try? JSONDecoder().decode(PersistedGeometry.self, from: data),
              saved.x.isFinite, saved.y.isFinite, saved.width.isFinite, saved.height.isFinite,
              saved.width >= Double(kMinWidth), saved.height >= Double(kMinHeight) else {
            return defaultFrame()
        }
        let raw = NSRect(x: saved.x, y: saved.y, width: saved.width, height: saved.height)
        // If external monitors were unplugged and saved rect no longer intersects any screen,
        // clamp cleanly onto the primary screen.
        let intersectsAny = NSScreen.screens.contains { !$0.visibleFrame.intersection(raw).isNull }
        return clampFrameToVisibleScreen(raw, preferCurrentScreen: intersectsAny)
    }

    private func persistGeometry(_ frame: NSRect) {
        let payload = PersistedGeometry(
            x: Double(round(frame.origin.x)),
            y: Double(round(frame.origin.y)),
            width: Double(round(frame.width)),
            height: Double(round(frame.height))
        )
        let configDir = configFileURL.deletingLastPathComponent()
        do {
            try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true)
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            var encoded = try encoder.encode(payload)
            encoded.append(0x0A)
            try encoded.write(to: configFileURL, options: .atomic)
        } catch {
            // Fail-open: never crash overlay if config directory is temporarily read-only.
        }
    }

    @objc private func handleScreenParametersChanged() {
        let clamped = clampFrameToVisibleScreen(panel.frame, preferCurrentScreen: true)
        if clamped != panel.frame {
            panel.setFrame(clamped, display: true)
            persistGeometry(clamped)
            updateMenuState()
            syncJSState()
        }
    }

    // MARK: - WKScriptMessageHandler (JS -> Swift Bridge)

    private func extractDouble(_ dict: [String: Any], key: String) -> CGFloat {
        if let n = dict[key] as? NSNumber {
            let val = CGFloat(n.doubleValue)
            if val.isFinite {
                return min(max(val, -kMaxDeltaPerEvent), kMaxDeltaPerEvent)
            }
        }
        return 0
    }

    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) {
        guard message.name == "idlecrewsOverlay" || message.name == "idlecrewsDrag",
              let body = message.body as? [String: Any],
              let type = body["type"] as? String else {
            return
        }

        switch type {
        case "drag":
            let phase = (body["phase"] as? String) ?? ""
            let dx = extractDouble(body, key: "dx")
            let dy = extractDouble(body, key: "dy")
            let done = (body["done"] as? Bool) ?? (phase == "end")

            if (phase == "move" || phase == "end") && (dx != 0 || dy != 0) {
                var origin = panel.frame.origin
                origin.x += dx
                origin.y -= dy // AppKit Y is bottom-up; CSS screenY is top-down
                panel.setFrameOrigin(origin)
            }
            if done || phase == "end" {
                let clamped = clampFrameToVisibleScreen(panel.frame, preferCurrentScreen: true)
                if clamped != panel.frame {
                    panel.setFrame(clamped, display: true)
                }
                persistGeometry(clamped)
                updateMenuState()
            }

        case "resize":
            let phase = (body["phase"] as? String) ?? ""
            let dw = extractDouble(body, key: "dw")
            let dh = extractDouble(body, key: "dh")
            let done = (body["done"] as? Bool) ?? (phase == "end")

            if (phase == "move" || phase == "end") && (dw != 0 || dh != 0) {
                let oldFrame = panel.frame
                let newW = min(max(oldFrame.width + dw, kMinWidth), kMaxWidth)
                let newH = min(max(oldFrame.height + dh, kMinHeight), kMaxHeight)
                let newOriginY = oldFrame.origin.y - (newH - oldFrame.height)
                let resized = NSRect(x: oldFrame.origin.x, y: newOriginY, width: newW, height: newH)
                panel.setFrame(resized, display: true)
            }
            if done || phase == "end" {
                let clamped = clampFrameToVisibleScreen(panel.frame, preferCurrentScreen: true)
                if clamped != panel.frame {
                    panel.setFrame(clamped, display: true)
                }
                persistGeometry(clamped)
                updateMenuState()
                syncJSState()
            }

        case "set_click_through":
            if let enabled = body["enabled"] as? Bool {
                setClickThrough(enabled, syncToJS: false)
            }

        case "set_size_preset":
            let w = extractDouble(body, key: "width")
            let h = extractDouble(body, key: "height")
            if w > 0 && h > 0 {
                applySizePreset(width: w, height: h, syncToJS: true)
            } else if let presetKey = body["preset"] as? String,
                      let preset = kSizePresets.first(where: { $0.key == presetKey }) {
                applySizePreset(width: preset.width, height: preset.height, syncToJS: true)
            }

        case "open_preview":
            openPreviewInBrowser()

        case "open_logs":
            openLogsInFinder()

        case "quit":
            requestCleanShutdown()

        default:
            break
        }
    }

    // MARK: - WKNavigationDelegate & WKUIDelegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        pageLoaded = true
        loadRetryCount = 0
        syncJSState()
        updateMenuState()
    }

    func webView(
        _ webView: WKWebView,
        didFailProvisionalNavigation navigation: WKNavigation!,
        withError error: Error
    ) {
        let nsErr = error as NSError
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        guard loadRetryCount < 5, !isShuttingDown else { return }
        loadRetryCount += 1
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
            guard let self = self, !self.isShuttingDown else { return }
            self.loadOverlayPage()
        }
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let targetURL = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        let scheme = (targetURL.scheme ?? "").lowercased()
        if scheme == "about" {
            decisionHandler(.allow)
            return
        }
        if (scheme == "http" || scheme == "https"),
           isLoopbackHost(targetURL.host),
           (targetURL.port ?? 80) == config.port,
           navigationAction.targetFrame != nil {
            decisionHandler(.allow)
            return
        }
        // Any external URL or new-window link opens safely in the user's default browser.
        if scheme == "http" || scheme == "https" {
            NSWorkspace.shared.open(targetURL)
        }
        decisionHandler(.cancel)
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url,
           let scheme = url.scheme?.lowercased(),
           (scheme == "http" || scheme == "https") {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    // MARK: - Parent PID Watchdog, Signals & Clean Shutdown

    private func setupParentWatchdog() {
        guard let pid = config.serverPid else { return }
        if kill(pid, 0) == -1 && errno == ESRCH {
            DispatchQueue.main.async { [weak self] in
                self?.requestCleanShutdown()
            }
            return
        }

        let source = DispatchSource.makeProcessSource(identifier: pid, eventMask: .exit, queue: .main)
        source.setEventHandler { [weak self] in
            self?.requestCleanShutdown()
        }
        source.resume()
        parentExitSource = source

        parentPollTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
            if kill(pid, 0) == -1 && errno == ESRCH {
                self?.requestCleanShutdown()
            }
        }
    }

    private func setupSignalHandlers() {
        signal(SIGINT, SIG_IGN)
        let intSrc = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        intSrc.setEventHandler { [weak self] in
            self?.requestCleanShutdown()
        }
        intSrc.resume()
        sigIntSource = intSrc

        signal(SIGTERM, SIG_IGN)
        let termSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termSrc.setEventHandler { [weak self] in
            self?.requestCleanShutdown()
        }
        termSrc.resume()
        sigTermSource = termSrc
    }

    private func cleanupResources() {
        smokeTimer?.invalidate()
        smokeTimer = nil
        parentPollTimer?.invalidate()
        parentPollTimer = nil
        parentExitSource?.cancel()
        parentExitSource = nil
        sigIntSource?.cancel()
        sigIntSource = nil
        sigTermSource?.cancel()
        sigTermSource = nil
        NotificationCenter.default.removeObserver(self)
        if let wv = webView {
            wv.configuration.userContentController.removeScriptMessageHandler(forName: "idlecrewsOverlay")
            wv.configuration.userContentController.removeScriptMessageHandler(forName: "idlecrewsDrag")
        }
        if let item = statusItem {
            NSStatusBar.system.removeStatusItem(item)
            statusItem = nil
        }
    }

    private func requestCleanShutdown() {
        guard !isShuttingDown else { return }
        isShuttingDown = true
        cleanupResources()
        NSApp.terminate(nil)
    }
}

// MARK: - Entry Point

guard let launchConfig = parseLaunchConfig(arguments: CommandLine.arguments) else {
    exit(2)
}

private let app = NSApplication.shared
private let delegate = MacOverlayAppDelegate(config: launchConfig)
app.delegate = delegate
app.run()
