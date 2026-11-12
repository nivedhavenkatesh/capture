import AppKit
import CoreGraphics
import Foundation

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private let hotKeys = HotKeys()

    private enum State { case idle, starting, recording, stopping, generating }
    private var state: State = .idle { didSet { refreshUI() } }

    private var session: Session?
    private var screen: ScreenRecorder?
    private var audio: AudioRecorder?
    private var tracker: EventTracker?
    private var tick: Timer?
    private var lastSessionDir: URL?
    private var lastMessage: String?
    private var hud: RecordingHUD?
    private var sigTerm: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        hotKeys.register(keyCode: Keys.r, modifiers: Keys.ctrlOptCmd, id: 1) { [weak self] in self?.toggle() }
        hotKeys.register(keyCode: Keys.m, modifiers: Keys.ctrlOptCmd, id: 2) { [weak self] in self?.marker() }
        refreshUI()
        // `pkill` / logout: save the session instead of losing it.
        signal(SIGTERM, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        src.setEventHandler { NSApp.terminate(nil) }
        src.resume()
        sigTerm = src
        // Ask for Screen Recording up front so the first real session doesn't fail.
        if !CGPreflightScreenCaptureAccess() { CGRequestScreenCaptureAccess() }
    }

    /// Opening the app again (Spotlight, Finder, Dock) while it's already running.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        switch state {
        case .recording:
            hud?.show()
        case .idle:
            showControlPanel()
        default:
            alert("Writing the feedback doc for your last recording… it will open when ready.")
        }
        return false
    }

    /// Finish a recording before quitting so nothing is lost (Quit menu, SIGTERM, logout).
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard state == .recording || state == .stopping, let session, let screen, let audio, let tracker else {
            return .terminateNow
        }
        hud?.hide()
        tracker.stop()
        audio.stop()
        Task { @MainActor in
            await screen.stop()
            try? session.write(display: (screen.displayWidth, screen.displayHeight, screen.scale), menuBar: screen.menuBarHeight)
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    /// macOS only applies a new Screen Recording grant after the app restarts,
    /// so offer to open the right Settings pane and to relaunch in one click.
    private func screenPermissionHelp() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.icon = NSApp.applicationIconImage
        a.messageText = "Allow Screen Recording"
        a.informativeText = """
        1. Click Open Settings.
        2. Turn on FeedbackCapture (use the one in Applications). If it isn't listed, click +, \
        choose Applications → FeedbackCapture.
        3. Come back here and click Relaunch. macOS only applies the change after a restart.
        """
        a.addButton(withTitle: "Open Settings")
        a.addButton(withTitle: "Relaunch")
        a.addButton(withTitle: "Cancel")
        switch a.runModal() {
        case .alertFirstButtonReturn:
            let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!
            NSWorkspace.shared.open(url)
            screenPermissionHelp()   // stay up so Relaunch is one click away
        case .alertSecondButtonReturn:
            relaunch()
        default:
            break
        }
    }

    private func relaunch() {
        let path = Bundle.main.bundlePath
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "sleep 1; /usr/bin/open \"\(path)\""]
        try? p.run()
        NSApp.terminate(nil)
    }

    private func showControlPanel() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.icon = NSApp.applicationIconImage
        a.messageText = "Feedback Capture"
        a.informativeText = "Press ⌃⌥⌘R anytime to start or stop a recording. While recording, a small pill with a Stop button sits at the bottom-right of your screen."
        a.addButton(withTitle: "Start Recording")
        a.addButton(withTitle: "Open Last Doc")
        a.addButton(withTitle: "Quit")
        a.addButton(withTitle: "Cancel")
        switch a.runModal() {
        case .alertFirstButtonReturn: start()
        case .alertSecondButtonReturn: openLastDoc()
        case .alertThirdButtonReturn: quit()
        default: break
        }
    }

    // MARK: Actions

    @objc private func toggle() {
        switch state {
        case .idle, .generating: start()
        case .recording: stop()
        default: break
        }
    }

    @objc private func marker() {
        guard state == .recording else { return }
        tracker?.addMarker()
        NSSound(named: "Tink")?.play()
    }

    private func start() {
        state = .starting
        Task { @MainActor in
            var startedAudio: AudioRecorder?
            do {
                guard CGPreflightScreenCaptureAccess() else {
                    CGRequestScreenCaptureAccess()   // makes sure the app is listed in Settings
                    self.state = .idle
                    self.screenPermissionHelp()
                    return
                }
                guard await AudioRecorder.requestPermission() else {
                    throw err("Microphone permission is needed. Enable FeedbackCapture in System Settings → Privacy & Security → Microphone.")
                }
                let session = try Session()
                let screen = ScreenRecorder()
                let audio = AudioRecorder()
                // Show the pill before capture starts so ScreenCaptureKit sees our window
                // and the app (pill included) is excluded from the recording.
                let hud = RecordingHUD(onStop: { [weak self] in self?.toggle() },
                                       onMarker: { [weak self] in self?.marker() })
                hud.show()
                self.hud = hud
                try audio.start(to: session.audioURL)
                startedAudio = audio
                session.markAudioStart()
                try await screen.start(to: session.videoURL) { [weak session] in
                    session?.videoStart = CACurrentMediaTime()
                }
                let tracker = EventTracker(session: session, recorder: screen)
                tracker.start()
                // macOS's own "Stop" (screen-recording menu) ends capture: finish normally.
                screen.onUnexpectedStop = { [weak self] in
                    if self?.state == .recording { self?.stop() }
                }
                self.session = session; self.screen = screen; self.audio = audio; self.tracker = tracker
                self.state = .recording
                NSSound(named: "Pop")?.play()
                self.tick = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refreshUI() }
            } catch {
                startedAudio?.stop()   // don't leave the mic recording if screen capture failed
                self.hud?.hide()
                self.hud = nil
                self.state = .idle
                self.alert(error.localizedDescription)
            }
        }
    }

    private func stop() {
        guard let session, let screen, let audio, let tracker else { return }
        state = .stopping
        tick?.invalidate()
        hud?.hide()
        hud = nil
        NSSound(named: "Bottle")?.play()
        Task { @MainActor in
            tracker.stop()
            audio.stop()
            await screen.stop()
            do {
                try session.write(display: (screen.displayWidth, screen.displayHeight, screen.scale), menuBar: screen.menuBarHeight)
            } catch {
                self.alert("Could not save session: \(error.localizedDescription)")
            }
            self.lastSessionDir = session.dir
            self.session = nil; self.screen = nil; self.audio = nil; self.tracker = nil
            self.generate(session.dir)
        }
    }

    private func generate(_ dir: URL) {
        state = .generating
        lastMessage = nil
        Generator.run(session: dir) { [weak self] ok, message in
            guard let self else { return }
            if self.state == .generating { self.state = .idle }
            self.lastMessage = ok ? nil : message
            self.refreshUI()
            if ok {
                if let doc = Self.docFile(in: dir) { NSWorkspace.shared.open(doc) }
            } else {
                NSSound(named: "Basso")?.play()
                NSWorkspace.shared.open(dir.appendingPathComponent("generate.log"))
            }
        }
    }

    @objc private func regenerateLast() {
        guard let dir = lastSessionDir ?? latestSessionOnDisk() else { return }
        generate(dir)
    }

    private var sharing = false
    private var pendingEdits: (URL, Data)?

    /// Uploads the last doc (or updates its existing link), copies the link and opens it.
    @objc private func shareLast() {
        guard let dir = lastSessionDir ?? latestSessionOnDisk() else { return }
        shareDoc(dir)
    }

    /// "Share link" button in a local doc opens feedbackcapture://share?session=<folder name>.
    /// Any web page could open that URL, so the folder must be one of ours and you confirm first.
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls where url.scheme == "feedbackcapture" && url.host == "share" { handleShareRequest(url) }
    }

    private func handleShareRequest(_ url: URL) {
        let name = URLComponents(url: url, resolvingAgainstBaseURL: false)?
            .queryItems?.first(where: { $0.name == "session" })?.value ?? ""
        guard !name.isEmpty, !name.contains("/"), !name.hasPrefix(".") else { return alert("That share request didn't name a feedback doc.") }
        let dir = Session.rootDir.appendingPathComponent(name)
        guard FileManager.default.fileExists(atPath: dir.appendingPathComponent("session.json").path),
              let doc = Self.docFile(in: dir) else { return alert("Couldn't find that feedback doc on this Mac.") }
        guard !sharing else { return }
        let q = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let editsJSON = q.first(where: { $0.name == "edits" })?.value
        let rev = q.first(where: { $0.name == "rev" })?.value ?? ""
        var hasEdits = false
        if let editsJSON, editsJSON.utf8.count < 500_000,
           let obj = try? JSONSerialization.jsonObject(with: Data(editsJSON.utf8)) as? [String: Any], !obj.isEmpty,
           let data = try? JSONSerialization.data(withJSONObject: ["rev": rev, "edits": obj]) {
            hasEdits = true
            pendingEdits = (dir, data)
        } else {
            pendingEdits = nil
        }
        let already = FileManager.default.fileExists(atPath: dir.appendingPathComponent("share.json").path)
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = already ? "Update the shared link?" : "Share this doc as a link?"
        a.informativeText = "“\(doc.deletingPathExtension().lastPathComponent)”\n\n"
            + (hasEdits ? "Your edits are saved into the doc first. " : "")
            + "After sharing, the doc on your Mac is no longer editable.\n\n" + (already
            ? "Uploads this version to its existing link (comments are kept), copies the link and sends it to your Slack."
            : "Anyone with the link can view it and comment. The link is copied and sent to your Slack.")
        a.addButton(withTitle: already ? "Update Link" : "Share")
        a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { pendingEdits = nil; return }
        if let (d, data) = pendingEdits, d == dir {
            try? data.write(to: dir.appendingPathComponent("edits.json"))
        }
        pendingEdits = nil
        shareDoc(dir)
    }

    private func shareDoc(_ dir: URL) {
        sharing = true; refreshUI()
        Generator.share(session: dir) { [weak self] ok, out, note in
            guard let self else { return }
            self.sharing = false; self.refreshUI()
            if ok, let url = URL(string: out), url.scheme == "https" {
                NSSound(named: "Glass")?.play()
                NSWorkspace.shared.open(url)   // the link is on your clipboard and in your Slack DMs
                if note.hasPrefix("Slack DM failed") || note.hasPrefix("Couldn't reach Slack") {
                    self.alert("The link is ready and copied, but it wasn't sent to Slack.\n\(note)\n\n\(out)")
                }
            } else {
                self.alert("Couldn't share the doc.\n\(out)")
            }
        }
    }

    @objc private func stopSharingLast() {
        guard let dir = lastSessionDir ?? latestSessionOnDisk() else { return }
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "Stop sharing this doc?"
        a.informativeText = "The link stops working and its comments are deleted. Your local copy stays."
        a.addButton(withTitle: "Stop Sharing")
        a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        sharing = true; refreshUI()
        Generator.share(session: dir, stop: true) { [weak self] ok, out, _ in
            self?.sharing = false; self?.refreshUI()
            self?.alert(ok ? "Stopped sharing. The link no longer works." : "Couldn't stop sharing.\n\(out)")
        }
    }

    @objc private func openFolder() {
        let root = lastSessionDir ?? Session.rootDir
        try? FileManager.default.createDirectory(at: Session.rootDir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(root)
    }

    @objc private func openLastDoc() {
        guard let dir = lastSessionDir ?? latestSessionOnDisk() else { return }
        if let doc = Self.docFile(in: dir) { NSWorkspace.shared.open(doc) } else { NSWorkspace.shared.open(dir) }
    }

    /// The doc is named after its title ("<title>.html"); the generator lists what it wrote in docfiles.json.
    static func docFile(in dir: URL) -> URL? {
        let fm = FileManager.default
        if let data = try? Data(contentsOf: dir.appendingPathComponent("docfiles.json")),
           let names = try? JSONDecoder().decode([String].self, from: data) {
            for ext in ["html", "md"] {
                if let n = names.first(where: { $0.hasSuffix(".\(ext)") && !$0.hasSuffix("transcript.md") }),
                   fm.fileExists(atPath: dir.appendingPathComponent(n).path) { return dir.appendingPathComponent(n) }
            }
        }
        for n in ["feedback.html", "feedback.md"] where fm.fileExists(atPath: dir.appendingPathComponent(n).path) {
            return dir.appendingPathComponent(n)
        }
        return nil
    }

    @objc private func quit() { NSApp.terminate(nil) }

    /// Copied links need "Paste from Other Apps" set to Allow; otherwise macOS would alert on every copy.
    /// The app only appears in that Settings list after it has asked once, so ask once here, on request.
    @objc private func copiedLinksSetup() {
        NSApp.activate(ignoringOtherApps: true)
        if #available(macOS 15.4, *), NSPasteboard.general.accessBehavior == .default {
            _ = NSPasteboard.general.string(forType: .string)   // one system alert: click Allow
        }
        let on = EventTracker.canReadClipboard
        let a = NSAlert()
        a.icon = NSApp.applicationIconImage
        a.messageText = on ? "Copied links are on" : "Include links you copy while recording"
        a.informativeText = on
            ? "Links (http/https only) you copy while recording are added to the doc. To turn this off, set FeedbackCapture to Ask or Deny in System Settings → Privacy & Security → Paste from Other Apps."
            : "In System Settings → Privacy & Security → Paste from Other Apps, set FeedbackCapture to Allow. Until then the app never reads your clipboard, so you won't see paste alerts."
        a.addButton(withTitle: on ? "OK" : "Open Settings")
        if !on { a.addButton(withTitle: "Cancel") }
        if a.runModal() == .alertFirstButtonReturn, !on {
            NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Pasteboard")!)
        }
        refreshUI()
    }

    private func latestSessionOnDisk() -> URL? {
        let items = (try? FileManager.default.contentsOfDirectory(at: Session.rootDir, includingPropertiesForKeys: nil)) ?? []
        return items.filter { $0.hasDirectoryPath }.sorted { $0.lastPathComponent > $1.lastPathComponent }.first
    }

    // MARK: UI

    private func refreshUI() {
        guard let button = statusItem?.button else { return }
        switch state {
        case .idle:
            button.image = NSImage(systemSymbolName: "record.circle", accessibilityDescription: "Feedback")
            button.title = lastMessage == nil ? "" : " !"
        case .starting:
            button.image = NSImage(systemSymbolName: "hourglass", accessibilityDescription: nil)
            button.title = ""
        case .recording:
            button.image = NSImage(systemSymbolName: "record.circle.fill", accessibilityDescription: "Recording")
            button.contentTintColor = .systemRed
            let s = Int(session?.now() ?? 0)
            button.title = String(format: " %d:%02d", s / 60, s % 60)
            hud?.update(seconds: s)
        case .stopping, .generating:
            button.image = NSImage(systemSymbolName: "doc.text.magnifyingglass", accessibilityDescription: "Generating")
            button.title = " writing…"
        }
        if state != .recording { button.contentTintColor = nil }
        button.imagePosition = .imageLeading
        statusItem.menu = buildMenu()
    }

    private func buildMenu() -> NSMenu {
        let menu = NSMenu()
        func item(_ title: String, _ sel: Selector?, key: String = "", enabled: Bool = true) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: sel, keyEquivalent: key)
            i.target = self
            i.isEnabled = enabled
            if !key.isEmpty { i.keyEquivalentModifierMask = [.control, .option, .command] }
            return i
        }
        menu.autoenablesItems = false
        switch state {
        case .recording:
            menu.addItem(item("Stop & Write Feedback", #selector(toggle), key: "r"))
            menu.addItem(item("Add Marker (screenshot now)", #selector(marker), key: "m"))
        case .idle, .generating:
            menu.addItem(item("Start Recording", #selector(toggle), key: "r"))
        default:
            menu.addItem(item("Working…", nil, enabled: false))
        }
        if state == .generating { menu.addItem(item("Writing feedback doc…", nil, enabled: false)) }
        if let lastMessage { menu.addItem(item("⚠︎ \(lastMessage)", nil, enabled: false)) }
        menu.addItem(.separator())
        menu.addItem(item("Open Last Feedback Doc", #selector(openLastDoc), enabled: state != .recording))
        menu.addItem(item("Regenerate Last Doc", #selector(regenerateLast), enabled: state == .idle))
        let shared = (lastSessionDir ?? latestSessionOnDisk()).map {
            FileManager.default.fileExists(atPath: $0.appendingPathComponent("share.json").path) } ?? false
        menu.addItem(item(shared ? "Copy Share Link (update)" : "Share Last Doc (copy link)", #selector(shareLast),
                          enabled: state == .idle && !sharing))
        if shared { menu.addItem(item("Stop Sharing Last Doc", #selector(stopSharingLast), enabled: state == .idle && !sharing)) }
        menu.addItem(item("Open Feedback Folder", #selector(openFolder)))
        let links = item("Include Copied Links", #selector(copiedLinksSetup))
        links.state = EventTracker.canReadClipboard ? .on : .off
        menu.addItem(links)
        menu.addItem(.separator())
        menu.addItem(item("Quit", #selector(quit)))
        return menu
    }

    private func alert(_ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "FeedbackCapture"
        a.informativeText = text
        a.runModal()
    }

    private func err(_ s: String) -> NSError {
        NSError(domain: "FeedbackCapture", code: 10, userInfo: [NSLocalizedDescriptionKey: s])
    }
}
