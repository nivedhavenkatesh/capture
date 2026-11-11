import AppKit

/// Small floating pill shown while recording: timer, Marker and Stop buttons.
/// The menu bar icon can be hidden behind the notch, so this is the always-visible control.
/// The app excludes itself from the screen recording, so the pill never shows up in screenshots.
final class RecordingHUD: NSObject {
    private let panel: NSPanel
    private let timeLabel = NSTextField(labelWithString: "0:00")
    private let onStop: () -> Void
    private let onMarker: () -> Void

    init(onStop: @escaping () -> Void, onMarker: @escaping () -> Void) {
        self.onStop = onStop
        self.onMarker = onMarker
        let size = NSSize(width: 236, height: 44)
        panel = NSPanel(contentRect: NSRect(origin: .zero, size: size),
                        styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        super.init()

        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isMovableByWindowBackground = true
        panel.hidesOnDeactivate = false
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        panel.sharingType = .none   // invisible to screen capture: our recording and Meet/Zoom shares

        let bg = NSVisualEffectView(frame: NSRect(origin: .zero, size: size))
        bg.material = .hudWindow
        bg.state = .active
        bg.blendingMode = .behindWindow
        bg.wantsLayer = true
        bg.layer?.cornerRadius = size.height / 2
        bg.layer?.masksToBounds = true

        let dot = NSImageView(image: NSImage(systemSymbolName: "record.circle.fill", accessibilityDescription: "Recording")!)
        dot.contentTintColor = .systemRed
        timeLabel.font = .monospacedDigitSystemFont(ofSize: 14, weight: .semibold)
        timeLabel.textColor = .labelColor

        let marker = NSButton(title: "Marker", target: self, action: #selector(markerTapped))
        marker.bezelStyle = .rounded
        marker.controlSize = .small
        marker.toolTip = "Screenshot this moment (⌃⌥⌘M)"
        let stop = NSButton(title: "Stop", target: self, action: #selector(stopTapped))
        stop.bezelStyle = .rounded
        stop.controlSize = .small
        stop.bezelColor = .systemRed
        stop.keyEquivalent = ""
        stop.toolTip = "Stop and write the feedback doc (⌃⌥⌘R)"

        let row = NSStackView(views: [dot, timeLabel, NSView(), marker, stop])
        row.orientation = .horizontal
        row.spacing = 8
        row.edgeInsets = NSEdgeInsets(top: 0, left: 14, bottom: 0, right: 10)
        row.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(row)
        NSLayoutConstraint.activate([
            row.leadingAnchor.constraint(equalTo: bg.leadingAnchor),
            row.trailingAnchor.constraint(equalTo: bg.trailingAnchor),
            row.centerYAnchor.constraint(equalTo: bg.centerYAnchor),
        ])
        panel.contentView = bg
    }

    func show() {
        // Bottom-right of the main screen, clear of the Dock; draggable from there.
        if let screen = NSScreen.main {
            let v = screen.visibleFrame
            panel.setFrameOrigin(NSPoint(x: v.maxX - panel.frame.width - 20, y: v.minY + 20))
        }
        update(seconds: 0)
        panel.orderFrontRegardless()
    }

    func update(seconds: Int) {
        timeLabel.stringValue = String(format: "%d:%02d", seconds / 60, seconds % 60)
    }

    func hide() { panel.orderOut(nil) }

    @objc private func stopTapped() { onStop() }
    @objc private func markerTapped() { onMarker() }
}
