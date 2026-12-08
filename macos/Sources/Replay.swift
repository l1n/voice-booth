import AVFoundation
import Foundation

/// `Booth --replay <project> [session]`: run a recorded session through the live path exactly as
/// if it were being recorded (recorder + clap detector + whisper windows + aligner) and report
/// what the app would have shown. `--write` saves the result as the session's live_align.json.
enum Replay {
    static func run(args: [String]) -> Bool {
        let root = AppModel.findRoot()
        guard let i = args.firstIndex(of: "--replay"), i + 1 < args.count else { return false }
        let proj = args[i + 1]
        let pdir = root.appendingPathComponent("projects/\(proj)")
        let sessions = ((try? FileManager.default.contentsOfDirectory(atPath: pdir.appendingPathComponent("sessions").path)) ?? [])
            .filter { !$0.hasPrefix(".") }.sorted()
        let sid = (i + 2 < args.count && !args[i + 2].hasPrefix("--")) ? args[i + 2] : (sessions.last ?? "")
        guard let audio = ["caf", "flac", "wav"].map({ pdir.appendingPathComponent("sessions/\(sid)/audio.\($0)") })
                .first(where: { FileManager.default.fileExists(atPath: $0.path) }) else { print("no session audio"); return false }
        let (code, out) = SelfTest.sh(root.appendingPathComponent("booth").path, ["export-script", proj], cwd: root)
        guard code == 0, let d = try? JSONDecoder().decode(ScriptDoc.self, from: Data(out.utf8)) else { print("no script"); return false }
        guard let f = try? AVAudioFile(forReading: audio) else { print("can't read \(audio.path)"); return false }
        let fmt = f.processingFormat
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("booth-replay-\(getpid()).caf")
        defer { try? FileManager.default.removeItem(at: tmp) }
        let rec = Recorder()
        try? rec.prepare(url: tmp, inputFormat: fmt)
        let al = LiveAligner(doc: d)
        al.beginSession(sid)
        var claps: [(Double, Float, Float)] = []
        rec.onClap = { claps.append((rec.elapsed, rec.lastClapFeatures.over, rec.lastClapFeatures.bright)); al.mark(rec.elapsed, explicit: false) }
        let ws = WhisperServer(root: root)
        do { try ws.start() } catch { print("whisper-server: \(error)"); return false }
        defer { ws.stop() }
        // wait for the model
        let probe = wavData([Int16](repeating: 0, count: 16000), rate: 16000)
        for _ in 0..<80 { if blocking({ await ws.transcribe(wav: probe) }) != nil { break }; usleep(250_000) }
        var nextASR = 1.2, passes = 0
        var loud: [(Double, Float, Float)] = []
        let t0 = Date()
        let chunk: AVAudioFrameCount = AVAudioFrameCount(fmt.sampleRate / 10)
        while f.framePosition < f.length {
            guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: chunk) else { break }
            do { try f.read(into: buf, frameCount: chunk) } catch { break }
            if buf.frameLength == 0 { break }
            rec.process(buf)
            if rec.lastClapFeatures.over >= 3 { loud.append((rec.elapsed, rec.lastClapFeatures.over, rec.lastClapFeatures.bright)) }
            if rec.elapsed >= nextASR {
                nextASR += 1.2
                if let (wav, start) = rec.recentWAV(), let r = blocking({ await ws.transcribe(wav: wav, offset: start) }) {
                    al.ingest(r.words, windowStart: start)
                    passes += 1
                }
            }
        }
        rec.finish()
        let items = Dictionary(uniqueKeysWithValues: d.items.map { ($0.id, $0) })
        let lines = al.takes.keys.count
        let multi = al.takes.filter { $0.value.count > 1 }.sorted { $0.value[0].t0 < $1.value[0].t0 }
        print(String(format: "replayed %@: %.0f s audio, %d passes in %.0f s", sid, rec.elapsed, passes, Date().timeIntervalSince(t0)))
        print("live claps: \(claps.count)", claps.map { String(format: "%.2f (+%.1f dB, treble %.1f)", $0.0, $0.1, $0.2) })
        print("near misses (>= 3 dB over speech peaks):", loud.map { String(format: "%.1f (+%.1f, treble %.1f)", $0.0, $0.1, $0.2) })
        print("lines with takes: \(lines) of \(d.items.filter { $0.kind == "say" }.count); with retakes: \(multi.count)")
        for (id, ts) in multi {
            print("  line \(id): \((items[id]?.text ?? "").prefix(60))")
            print("     ", ts.map { String(format: "%.2f-%.2f", $0.t0, $0.t1) }.joined(separator: "  "))
        }
        if args.contains("--write") {
            let enc = JSONEncoder(); enc.outputFormatting = [.sortedKeys]
            if let data = try? enc.encode(al.saved(session: sid)) {
                try? data.write(to: pdir.appendingPathComponent("sessions/\(sid)/live_align.json"))
                print("wrote live_align.json")
            }
        }
        return true
    }

    static func blocking<T>(_ f: @escaping () async -> T?) -> T? {
        let sem = DispatchSemaphore(value: 0)
        nonisolated(unsafe) var out: T?
        Task.detached { out = await f(); sem.signal() }
        sem.wait()
        return out
    }
}
