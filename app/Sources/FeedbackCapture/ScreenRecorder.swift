import AVFoundation
import CoreImage
import Foundation
import QuartzCore
import ScreenCaptureKit
import UniformTypeIdentifiers

/// Records the main display to a .mov and keeps the most recent frame in memory
/// so a full-resolution screenshot can be saved instantly on click.
final class ScreenRecorder: NSObject, SCStreamOutput, SCStreamDelegate, SCRecordingOutputDelegate {
    private var stream: SCStream?
    private var recording: SCRecordingOutput?
    private let frameQueue = DispatchQueue(label: "fc.frames")
    private let writeQueue = DispatchQueue(label: "fc.pngwrite", qos: .utility)
    private let ciContext = CIContext(options: [.cacheIntermediates: false])
    private var latestFrame: CVPixelBuffer?
    private let frameLock = NSLock()
    private var finishContinuation: CheckedContinuation<Void, Never>?
    private var onStarted: (() -> Void)?
    private var stopRequested = false
    private var ended = false
    /// Called on the main queue if capture ends without stop() being called
    /// (e.g. the user hit "Stop" in macOS's screen-recording menu).
    var onUnexpectedStop: (() -> Void)?

    private(set) var displayWidth: Double = 0
    private(set) var displayHeight: Double = 0
    private(set) var scale: Double = 2
    /// Frame of the recorded display in AppKit global coordinates (bottom-left origin).
    private(set) var displayFrame: CGRect = .zero
    /// Height of the menu bar on the recorded display, so the doc can crop it out.
    private(set) var menuBarHeight: Double = 0

    func start(to url: URL, onStarted: @escaping () -> Void) async throws {
        self.onStarted = onStarted
        // All windows, not just on-screen ones: our recording pill appears after capture starts,
        // and an app is only in this list (and so excludable) if it has windows.
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        let mainID = CGMainDisplayID()
        guard let display = content.displays.first(where: { $0.displayID == mainID }) ?? content.displays.first else {
            throw NSError(domain: "FeedbackCapture", code: 1, userInfo: [NSLocalizedDescriptionKey: "No display found"])
        }
        // Don't record our own menu-bar app.
        let ownPID = ProcessInfo.processInfo.processIdentifier
        let ownBundle = Bundle.main.bundleIdentifier
        let ownApps = content.applications.filter { $0.processID == ownPID || $0.bundleIdentifier == ownBundle }
        let filter = SCContentFilter(display: display, excludingApplications: ownApps, exceptingWindows: [])

        scale = Double(filter.pointPixelScale)
        displayWidth = Double(display.width)
        displayHeight = Double(display.height)
        displayFrame = CGDisplayBounds(display.displayID)
        if let screen = NSScreen.screens.first(where: {
            ($0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID) == display.displayID
        }) {
            menuBarHeight = Double(screen.frame.maxY - screen.visibleFrame.maxY)
        }
        // CGDisplayBounds is top-left origin in global space; convert to AppKit (bottom-left).
        if let primary = NSScreenFrames.primaryHeight {
            displayFrame.origin.y = primary - displayFrame.origin.y - displayFrame.height
        }

        let cfg = SCStreamConfiguration()
        cfg.width = Int(displayWidth * scale)
        cfg.height = Int(displayHeight * scale)
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 20)
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.showsCursor = true
        cfg.queueDepth = 6
        cfg.capturesAudio = false

        let stream = SCStream(filter: filter, configuration: cfg, delegate: self)
        let recCfg = SCRecordingOutputConfiguration()
        recCfg.outputURL = url
        recCfg.outputFileType = .mov
        recCfg.videoCodecType = .h264
        let rec = SCRecordingOutput(configuration: recCfg, delegate: self)
        try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: frameQueue)
        try stream.addRecordingOutput(rec)
        try await stream.startCapture()
        self.stream = stream
        self.recording = rec
    }

    func stop() async {
        guard let stream else { return }
        stopRequested = true
        if ended { cleanup(); return }   // macOS already stopped it
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            finishContinuation = cont
            Task {
                try? await stream.stopCapture()
                // Safety net in case the finish callback never arrives.
                try? await Task.sleep(nanoseconds: 4_000_000_000)
                self.resumeFinish()
            }
        }
        cleanup()
    }

    private func cleanup() {
        stream = nil
        recording = nil
        frameLock.withLock { latestFrame = nil }
    }

    private func endedOnItsOwn() {
        ended = true
        DispatchQueue.main.async {
            if !self.stopRequested { self.onUnexpectedStop?() }
        }
    }

    private func resumeFinish() {
        frameQueue.async {
            self.finishContinuation?.resume()
            self.finishContinuation = nil
        }
    }

    /// Saves the latest frame as PNG. Returns false if no frame is available yet.
    @discardableResult
    func saveSnapshot(to url: URL) -> Bool {
        let buffer = frameLock.withLock { latestFrame }
        guard let buffer else { return false }
        let ci = CIImage(cvPixelBuffer: buffer)
        guard let cg = ciContext.createCGImage(ci, from: ci.extent) else { return false }
        writeQueue.async {
            guard let dest = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else { return }
            CGImageDestinationAddImage(dest, cg, nil)
            CGImageDestinationFinalize(dest)
        }
        return true
    }

    // MARK: SCStreamOutput
    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sampleBuffer.isValid,
              let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let statusRaw = attachments.first?[.status] as? Int,
              SCFrameStatus(rawValue: statusRaw) == .complete,
              let pb = sampleBuffer.imageBuffer else { return }
        frameLock.withLock { latestFrame = pb }
    }

    // MARK: SCStreamDelegate
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        NSLog("FeedbackCapture stream stopped: \(error.localizedDescription)")
        endedOnItsOwn()
        resumeFinish()
    }

    // MARK: SCRecordingOutputDelegate
    func recordingOutputDidStartRecording(_ recordingOutput: SCRecordingOutput) {
        let cb = onStarted
        onStarted = nil
        cb?()
    }

    func recordingOutputDidFinishRecording(_ recordingOutput: SCRecordingOutput) {
        if !stopRequested { endedOnItsOwn() }
        resumeFinish()
    }

    func recordingOutput(_ recordingOutput: SCRecordingOutput, didFailWithError error: Error) {
        NSLog("FeedbackCapture recording failed: \(error.localizedDescription)")
        endedOnItsOwn()
        resumeFinish()
    }
}

import AppKit
enum NSScreenFrames {
    static var primaryHeight: CGFloat? { NSScreen.screens.first?.frame.height }
}
