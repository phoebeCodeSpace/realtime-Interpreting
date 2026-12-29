import AVFoundation
import CoreMedia
import Darwin
import Foundation
import ScreenCaptureKit

/// Capture macOS system/meeting audio via ScreenCaptureKit and write
/// PCM s16le mono 16 kHz frames to stdout.
@available(macOS 13.0, *)
final class AudioTap: NSObject, SCStreamOutput, SCStreamDelegate {
    private var stream: SCStream?
    private let writerQueue = DispatchQueue(label: "interpreting.system-audio.writer")

    func start() async throws {
        // Avoid stdio block-buffering when stdout is a pipe.
        setvbuf(stdout, nil, _IONBF, 0)
        setvbuf(stderr, nil, _IONBF, 0)

        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first else {
            throw CaptureError.noDisplay
        }

        let filter = SCContentFilter(display: display, excludingApplications: [], exceptingWindows: [])
        let config = SCStreamConfiguration()
        config.capturesAudio = true
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 16_000
        config.channelCount = 1
        // Minimal video plane — we only need audio.
        config.width = 2
        config.height = 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1)

        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        try stream.addStreamOutput(self, type: .audio, sampleHandlerQueue: writerQueue)
        try await stream.startCapture()
        self.stream = stream

        fputs("system-audio-capture: started\n", stderr)
    }

    func stop() async {
        if let stream {
            try? await stream.stopCapture()
        }
        self.stream = nil
    }

    func stream(_: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio else { return }
        guard let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(formatDesc)
        else { return }
        let asbd = asbdPtr.pointee

        guard let blockBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        var length = 0
        var dataPointer: UnsafeMutablePointer<Int8>?
        let status = CMBlockBufferGetDataPointer(
            blockBuffer,
            atOffset: 0,
            lengthAtOffsetOut: nil,
            totalLengthOut: &length,
            dataPointerOut: &dataPointer
        )
        guard status == kCMBlockBufferNoErr, let dataPointer, length > 0 else { return }

        // Convert whatever PCM ScreenCaptureKit gives us into s16le mono.
        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let srcChannels = Int(max(1, asbd.mChannelsPerFrame))
        var pcm = [Int16]()

        if isFloat {
            let floatCount = length / MemoryLayout<Float>.size
            let floats = UnsafeRawPointer(dataPointer).bindMemory(to: Float.self, capacity: floatCount)
            let frames = floatCount / srcChannels
            pcm.reserveCapacity(frames)
            for f in 0..<frames {
                var acc: Float = 0
                for c in 0..<srcChannels {
                    acc += floats[f * srcChannels + c]
                }
                let mono = acc / Float(srcChannels)
                let clipped = max(-1.0, min(1.0, mono))
                pcm.append(Int16(clipped * 32767.0))
            }
        } else {
            let intCount = length / MemoryLayout<Int16>.size
            let ints = UnsafeRawPointer(dataPointer).bindMemory(to: Int16.self, capacity: intCount)
            let frames = intCount / srcChannels
            pcm.reserveCapacity(frames)
            for f in 0..<frames {
                var acc = 0
                for c in 0..<srcChannels {
                    acc += Int(ints[f * srcChannels + c])
                }
                pcm.append(Int16(clamping: acc / srcChannels))
            }
        }

        pcm.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            _ = Darwin.write(STDOUT_FILENO, base, raw.count)
        }
    }

    func stream(_: SCStream, didStopWithError error: Error) {
        fputs("system-audio-capture stopped: \(error)\n", stderr)
        exit(2)
    }
}

enum CaptureError: Error {
    case noDisplay
}

@available(macOS 13.0, *)
@main
struct App {
    static func main() async {
        let tap = AudioTap()
        do {
            try await tap.start()
        } catch {
            fputs("failed to start capture: \(error)\n", stderr)
            fputs(
                "Grant Screen Recording permission (System Settings → Privacy & Security → Screen Recording) to Terminal/Cursor, then retry.\n",
                stderr
            )
            exit(1)
        }

        let sig = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        signal(SIGTERM, SIG_IGN)
        sig.setEventHandler {
            Task {
                await tap.stop()
                exit(0)
            }
        }
        sig.resume()

        // Wait forever.
        try? await Task.sleep(nanoseconds: UInt64.max)
    }
}
