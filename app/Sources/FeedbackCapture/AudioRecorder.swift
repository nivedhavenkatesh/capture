import AVFoundation
import Foundation

/// Records the microphone as 16 kHz mono 16-bit WAV, which Whisper reads directly.
final class AudioRecorder {
    private var recorder: AVAudioRecorder?

    static func requestPermission() async -> Bool {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized: return true
        case .notDetermined: return await AVCaptureDevice.requestAccess(for: .audio)
        default: return false
        }
    }

    func start(to url: URL) throws {
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatLinearPCM,
            AVSampleRateKey: 16_000,
            AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsBigEndianKey: false,
        ]
        let r = try AVAudioRecorder(url: url, settings: settings)
        guard r.prepareToRecord(), r.record() else {
            throw NSError(domain: "FeedbackCapture", code: 2, userInfo: [NSLocalizedDescriptionKey: "Could not start microphone recording"])
        }
        recorder = r
    }

    func stop() {
        recorder?.stop()
        recorder = nil
    }
}
