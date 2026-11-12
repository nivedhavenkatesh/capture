import AppKit
import Foundation

/// Watches global clicks and scrolls, and records each one with a screenshot and
/// context (front app, window title, browser URL).
final class EventTracker {
    private let session: Session
    private let recorder: ScreenRecorder
    private var monitors: [Any] = []
    private var scrollTimer: Timer?
    private var lastScrollShot: Double = -10
    private let contextQueue = DispatchQueue(label: "fc.context")
    private var urlCache: [String: String] = [:]   // "bundleID|title" -> url
    private var visitTimer: Timer?
    private var lastVisit = ""                      // "bundleID|title|url" of the last recorded visit
    private var savedIcons: Set<String> = []
    private var pasteboardCount = NSPasteboard.general.changeCount
    private var lastCopiedURL = ""
    private static let ignoredApps: Set<String> = [
        "com.apple.loginwindow", "com.apple.dock", "com.apple.systemuiserver", "com.apple.controlcenter",
        "com.apple.notificationcenterui", "com.apple.Spotlight", "com.apple.WindowManager",
    ]

    init(session: Session, recorder: ScreenRecorder) {
        self.session = session
        self.recorder = recorder
    }

    func start() {
        if let m = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown], handler: { [weak self] e in
            self?.handleClick(e)
        }) { monitors.append(m) }
        if let m = NSEvent.addGlobalMonitorForEvents(matching: [.scrollWheel], handler: { [weak self] _ in
            self?.handleScroll()
        }) { monitors.append(m) }
        // Note every app / page / file you look at (not just where you click), for the doc's Sources.
        checkVisit()
        visitTimer = Timer.scheduledTimer(withTimeInterval: 1.5, repeats: true) { [weak self] _ in self?.checkVisit() }
        if let t = visitTimer { RunLoop.main.add(t, forMode: .common) }
    }

    func stop() {
        monitors.forEach { NSEvent.removeMonitor($0) }
        monitors.removeAll()
        scrollTimer?.invalidate()
        visitTimer?.invalidate()
        contextQueue.sync {}   // let pending events finish writing
    }

    func addMarker() {
        record(type: "marker", location: NSEvent.mouseLocation, includePoint: true)
    }

    private func handleClick(_ e: NSEvent) {
        record(type: e.type == .rightMouseDown ? "right_click" : "click", location: NSEvent.mouseLocation, includePoint: true)
    }

    private func handleScroll() {
        scrollTimer?.invalidate()
        scrollTimer = Timer.scheduledTimer(withTimeInterval: 0.7, repeats: false) { [weak self] _ in
            guard let self else { return }
            let t = self.session.now()
            guard t - self.lastScrollShot > 1.5 else { return }
            self.lastScrollShot = t
            self.record(type: "scroll", location: NSEvent.mouseLocation, includePoint: false)
        }
    }

    private func record(type: String, location: NSPoint, includePoint: Bool) {
        let t = session.now()
        // Only the Marker takes a screenshot; clicks and scrolls are noted (where, which page) without one.
        var saved = false, rel = ""
        if type == "marker" {
            let (url, r) = session.nextShotURL(prefix: type)
            saved = recorder.saveSnapshot(to: url); rel = r
        }

        var event = CaptureEvent(t: t, type: type)
        let frame = recorder.displayFrame
        if includePoint, frame.contains(location) {
            let x = location.x - frame.minX
            let y = frame.maxY - location.y
            event.x = x; event.y = y
            event.px = x * recorder.scale; event.py = y * recorder.scale
        }
        if saved { event.screenshot = rel }

        let front = NSWorkspace.shared.frontmostApplication
        event.app = front?.localizedName
        let pid = front?.processIdentifier
        let bundleID = front?.bundleIdentifier
        event.bundleID = bundleID

        contextQueue.async { [self] in
            if let pid { event.windowTitle = Self.frontWindowTitle(pid: pid) }
            if let bundleID { event.url = browserURL(bundleID: bundleID, title: event.windowTitle ?? "") }
            session.add(event)
        }
    }

    /// True when macOS lets the app read the clipboard silently ("Paste from Other Apps" set to Allow).
    /// Anything else would show a system alert on every read, so copied links are skipped instead.
    static var canReadClipboard: Bool {
        if #available(macOS 15.4, *) { return NSPasteboard.general.accessBehavior == .alwaysAllow }
        return true
    }

    /// Links you copy while recording (only http/https URLs; any other clipboard content is ignored, never stored).
    private func checkClipboard() {
        let pb = NSPasteboard.general
        guard pb.changeCount != pasteboardCount else { return }   // reading changeCount never prompts
        pasteboardCount = pb.changeCount
        guard Self.canReadClipboard else { return }
        guard let raw = pb.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines),
              raw.count < 2000, !raw.contains(where: { $0.isWhitespace }),
              let comps = URLComponents(string: raw), ["http", "https"].contains(comps.scheme?.lowercased() ?? ""),
              comps.host != nil, raw != lastCopiedURL else { return }
        lastCopiedURL = raw
        var e = CaptureEvent(t: session.now(), type: "copy")
        let front = NSWorkspace.shared.frontmostApplication
        e.app = front?.localizedName; e.bundleID = front?.bundleIdentifier; e.url = raw
        contextQueue.async { [session] in session.add(e) }
    }

    private func checkVisit() {
        checkClipboard()
        guard let front = NSWorkspace.shared.frontmostApplication, let bundleID = front.bundleIdentifier,
              bundleID != Bundle.main.bundleIdentifier, !Self.ignoredApps.contains(bundleID) else { return }
        let t = session.now()
        let pid = front.processIdentifier
        let name = front.localizedName
        saveIcon(front)
        contextQueue.async { [self] in
            let title = Self.frontWindowTitle(pid: pid)
            let url = browserURL(bundleID: bundleID, title: title ?? "")
            let key = "\(bundleID)|\(title ?? "")|\(url ?? "")"
            guard key != lastVisit else { return }
            lastVisit = key
            var e = CaptureEvent(t: t, type: "visit")
            e.app = name; e.windowTitle = title; e.url = url; e.bundleID = bundleID
            session.add(e)
        }
    }

    /// Keeps a small copy of each app's icon (used in the doc's Sources for apps without a web page, e.g. Figma).
    private func saveIcon(_ app: NSRunningApplication) {
        guard let id = app.bundleIdentifier, !savedIcons.contains(id), let bundleURL = app.bundleURL else { return }
        savedIcons.insert(id)
        let icon = NSWorkspace.shared.icon(forFile: bundleURL.path)
        let size = NSSize(width: 64, height: 64)
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 64, pixelsHigh: 64, bitsPerSample: 8,
                                         samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                         bytesPerRow: 0, bitsPerPixel: 0) else { return }
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        icon.draw(in: NSRect(origin: .zero, size: size))
        NSGraphicsContext.restoreGraphicsState()
        let dir = session.dir.appendingPathComponent("appicons")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? rep.representation(using: .png, properties: [:])?.write(to: dir.appendingPathComponent("\(id).png"))
    }

    private static func frontWindowTitle(pid: pid_t) -> String? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return nil }
        for w in list where (w[kCGWindowOwnerPID as String] as? pid_t) == pid && (w[kCGWindowLayer as String] as? Int) == 0 {
            if let name = w[kCGWindowName as String] as? String, !name.isEmpty { return name }
        }
        return nil
    }

    private static let chromium: Set<String> = [
        "com.google.Chrome", "company.thebrowser.Browser", "com.brave.Browser",
        "com.microsoft.edgemac", "ai.perplexity.comet", "com.vivaldi.Vivaldi",
    ]

    /// Asks the browser for its active tab URL. Cached per window title so the
    /// AppleScript call only runs when the page changes.
    private func browserURL(bundleID: String, title: String) -> String? {
        let key = "\(bundleID)|\(title)"
        if let cached = urlCache[key] { return cached.isEmpty ? nil : cached }
        let script: String
        if bundleID == "com.apple.Safari" {
            script = "tell application id \"com.apple.Safari\" to get URL of front document"
        } else if Self.chromium.contains(bundleID) {
            script = "tell application id \"\(bundleID)\" to get URL of active tab of front window"
        } else {
            return nil
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        p.arguments = ["-e", script]
        let out = Pipe()
        p.standardOutput = out
        p.standardError = Pipe()
        do { try p.run() } catch { return nil }
        p.waitUntilExit()
        let s = String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        urlCache[key] = s
        return s.isEmpty ? nil : s
    }
}

extension CaptureEvent {
    init(t: Double, type: String) {
        self.init(t: t, type: type, x: nil, y: nil, px: nil, py: nil, screenshot: nil, app: nil, windowTitle: nil, url: nil)
    }
}
