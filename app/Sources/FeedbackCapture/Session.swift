import Foundation
import QuartzCore

/// One thing that happened during a recording: a click, a marker, or a scroll that settled.
struct CaptureEvent: Codable {
    var t: Double              // seconds since audio start (the transcript clock)
    var type: String           // "click" | "right_click" | "marker" | "scroll" | "visit" (front app/page changed)
    var x: Double?             // points, top-left origin, relative to the recorded display
    var y: Double?
    var px: Double?            // same position in screenshot pixels
    var py: Double?
    var screenshot: String?    // relative path inside the session folder
    var app: String?
    var windowTitle: String?
    var url: String?
    var bundleID: String? = nil
}

struct SessionInfo: Codable {
    var startedAt: String
    var durationSeconds: Double
    var displayWidthPoints: Double
    var displayHeightPoints: Double
    var scale: Double
    var videoFile: String
    var audioFile: String
    var videoOffsetSeconds: Double   // video t = audio t - videoOffsetSeconds
    var menuBarHeightPoints: Double  // cropped out of doc screenshots
    var screenshotMode: String = "markers"   // screenshots only on Marker / when you say "take a screenshot"
}

/// Owns the session folder and the shared clock.
final class Session {
    let dir: URL
    let shotsDir: URL
    let startDate = Date()
    private(set) var audioStart: CFTimeInterval = CACurrentMediaTime()
    var videoStart: CFTimeInterval?
    private var events: [CaptureEvent] = []
    private let lock = NSLock()
    private var shotCounter = 0

    init() throws {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd_HHmmss"
        let root = Session.rootDir
        dir = root.appendingPathComponent(fmt.string(from: startDate), isDirectory: true)
        shotsDir = dir.appendingPathComponent("shots", isDirectory: true)
        try FileManager.default.createDirectory(at: shotsDir, withIntermediateDirectories: true)
    }

    static var rootDir: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Documents/Feedback", isDirectory: true)
    }

    var videoURL: URL { dir.appendingPathComponent("recording.mov") }
    var audioURL: URL { dir.appendingPathComponent("audio.wav") }

    func markAudioStart() { audioStart = CACurrentMediaTime() }

    func now() -> Double { CACurrentMediaTime() - audioStart }

    func nextShotURL(prefix: String) -> (URL, String) {
        lock.lock(); defer { lock.unlock() }
        shotCounter += 1
        let name = String(format: "%@_%03d.png", prefix, shotCounter)
        return (shotsDir.appendingPathComponent(name), "shots/\(name)")
    }

    func add(_ e: CaptureEvent) {
        lock.lock(); events.append(e); lock.unlock()
    }

    func write(display: (w: Double, h: Double, scale: Double), menuBar: Double = 0) throws {
        lock.lock()
        let sorted = events.sorted { $0.t < $1.t }
        lock.unlock()
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        try enc.encode(sorted).write(to: dir.appendingPathComponent("events.json"))
        let iso = ISO8601DateFormatter()
        let info = SessionInfo(
            startedAt: iso.string(from: startDate),
            durationSeconds: now(),
            displayWidthPoints: display.w,
            displayHeightPoints: display.h,
            scale: display.scale,
            videoFile: "recording.mov",
            audioFile: "audio.wav",
            videoOffsetSeconds: (videoStart ?? audioStart) - audioStart,
            menuBarHeightPoints: menuBar
        )
        try enc.encode(info).write(to: dir.appendingPathComponent("session.json"))
    }
}
