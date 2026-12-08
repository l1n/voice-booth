import AVFoundation
import SwiftUI

/// Peak envelope of a session at 100 bins/s. Appended live from the audio thread, read by the UI.
final class Envelope: @unchecked Sendable {
    static let binsPerSecond = 100.0
    private var bins: [Float] = []
    private var acc: Float = 0
    private var accN = 0
    private let samplesPerBin: Int
    private let lock = NSLock()

    init(sampleRate: Double) { samplesPerBin = max(1, Int(sampleRate / Envelope.binsPerSecond)) }

    func push(_ p: UnsafePointer<Float>, count n: Int) {
        lock.lock(); defer { lock.unlock() }
        for i in 0..<n {
            let v = abs(p[i])
            if v > acc { acc = v }
            accN += 1
            if accN == samplesPerBin { bins.append(acc); acc = 0; accN = 0 }
        }
    }

    func append(bins b: [Float]) { lock.lock(); bins += b; lock.unlock() }

    var duration: Double { lock.lock(); defer { lock.unlock() }; return Double(bins.count) / Envelope.binsPerSecond }

    private var thresholdCache: Float?
    /// Voice threshold: ~10 dB over the room tone recorded at the start of every session.
    var threshold: Float {
        lock.lock(); defer { lock.unlock() }
        if let t = thresholdCache { return t }
        let a = Int(0.5 * Envelope.binsPerSecond), b = min(bins.count, Int(2.5 * Envelope.binsPerSecond))
        guard b - a >= 100 else { return 0.006 }
        let room = bins[a..<b].sorted()[(b - a) / 2]
        let t = max(room * 3.2, 0.004)
        thresholdCache = t
        return t
    }

    /// Widen [t0, t1] to the surrounding voiced audio (word timings can clip a soft onset, and a
    /// misheard first word starts the take late), crossing pauses shorter than 150 ms.
    func snap(_ t0: Double, _ t1: Double, back: Double = 1.0, forward: Double = 0.6, snapEnd: Bool = true) -> (Double, Double) {
        let thr = threshold
        lock.lock(); defer { lock.unlock() }
        let bps = Envelope.binsPerSecond, n = bins.count
        guard n > 0 else { return (t0, t1) }
        func walk(from t: Double, step: Int, limit: Double) -> Double {
            var i = max(0, min(n - 1, Int(t * bps))), best = i, quiet = 0
            let stop = max(0, min(n - 1, Int(limit * bps)))
            while i != stop {
                i += step
                if bins[i] > thr { best = i; quiet = 0 } else { quiet += 1; if quiet > 15 { break } }
            }
            return Double(best) / bps
        }
        let a = min(t0, walk(from: t0, step: -1, limit: t0 - back) - 0.03)
        let b = snapEnd ? max(t1, walk(from: t1, step: 1, limit: t1 + forward) + 0.05) : t1
        return (max(0, a), b)
    }
    var peak: Float { lock.lock(); defer { lock.unlock() }; return bins.max() ?? 0 }

    /// `count` peak values spanning [t0, t1).
    func bars(_ t0: Double, _ t1: Double, count: Int) -> [Float] {
        guard count > 0, t1 > t0 else { return [] }
        lock.lock(); defer { lock.unlock() }
        var out = [Float](repeating: 0, count: count)
        let a = t0 * Envelope.binsPerSecond, span = (t1 - t0) * Envelope.binsPerSecond
        for k in 0..<count {
            let lo = Int(a + span * Double(k) / Double(count))
            let hi = max(lo + 1, Int(a + span * Double(k + 1) / Double(count)))
            var m: Float = 0
            var i = max(0, lo)
            while i < min(hi, bins.count) { m = max(m, bins[i]); i += 1 }
            out[k] = m
        }
        return out
    }

    /// Envelope of an audio file on disk (CAF/FLAC/WAV), first channel.
    static func load(url: URL) -> Envelope? {
        guard let f = try? AVAudioFile(forReading: url) else { return nil }
        let fmt = f.processingFormat
        let env = Envelope(sampleRate: fmt.sampleRate)
        let chunk: AVAudioFrameCount = 65536
        guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: chunk) else { return nil }
        while f.framePosition < f.length {
            do { try f.read(into: buf, frameCount: chunk) } catch { break }
            if buf.frameLength == 0 { break }
            if let ch = buf.floatChannelData?[0] { env.push(ch, count: Int(buf.frameLength)) }
        }
        return env
    }
}

/// Where each take of a line is drawn in its strip.
struct TakeSlot { let index: Int; let x: Double; let w: Double; let t0: Double; let t1: Double; let current: Bool }

enum TakeLayout {
    static let pps = 70.0              // px per second for the current take
    static let maxOld = 3              // replaced takes shown (older ones collapse into "+N")

    static func slots(_ takes: [Take], width: Double, liveEnd: Double?) -> (slots: [TakeSlot], hidden: Int, labelX: Double) {
        var out: [TakeSlot] = []
        let hidden = max(0, takes.count - 1 - maxOld)
        var x = hidden > 0 ? 26.0 : 0
        for (k, t) in takes.enumerated() where k >= hidden {
            let isLast = k == takes.count - 1
            let t1 = isLast ? max(t.t1, liveEnd ?? t.t1) : t.t1
            let dur = max(0.05, t1 - t.t0)
            if isLast {
                let w = max(10, min(dur * pps, width - x - 90))
                out.append(TakeSlot(index: k, x: x, w: w, t0: t.t0, t1: t1, current: true))
                x += w
            } else {
                let w = max(8, min(dur * pps * 0.3, 80))
                out.append(TakeSlot(index: k, x: x, w: w, t0: t.t0, t1: t1, current: false))
                x += w + 14
            }
        }
        return (out, hidden, x + 8)
    }
}

/// The waveform strip under a script line: replaced takes small and grey, the current take full size
/// (red and growing while it's being recorded). Click a take to hear it.
struct TakeStrip: View {
    @EnvironmentObject var m: AppModel
    let item: ScriptItem
    let takes: [Take]

    var body: some View {
        let live = liveEnd
        let takes = shown
        let playing = m.playing?.item == item.id ? m.playing?.take : nil
        let progress = m.playProgress
        let _ = m.envVersion
        Canvas { ctx, size in
            let (slots, hidden, labelX) = TakeLayout.slots(takes, width: size.width, liveEnd: live)
            let mid = size.height / 2
            if hidden > 0 {
                ctx.draw(Text("+\(hidden)").font(.system(size: 10)).foregroundStyle(.secondary),
                         at: CGPoint(x: 0, y: mid), anchor: .leading)
            }
            for s in slots {
                let take = takes[s.index]
                let isLive = s.current && live != nil
                let color: Color = isLive ? .red : (s.current ? .accentColor : Color.secondary.opacity(0.45))
                let barH = s.current ? size.height : size.height * 0.55
                let n = max(1, Int(s.w / 3))              // 2 pt bars on a 3 pt grid
                if let env = m.envelopes[take.session] {
                    let bars = env.bars(s.t0, s.t1, count: n)
                    var path = Path()
                    let x0 = s.x.rounded()
                    for (k, v) in bars.enumerated() {
                        let db = 20 * log10(max(Double(v), 1e-6))
                        let lv = max(0.04, min(1, (db + 54) / 54))
                        let h = barH * lv
                        path.addRoundedRect(in: CGRect(x: x0 + Double(k) * 3, y: mid - h / 2, width: 2, height: h),
                                            cornerSize: CGSize(width: 0.8, height: 0.8))
                    }
                    ctx.fill(path, with: .color(color))
                } else {
                    ctx.fill(Path(CGRect(x: s.x, y: mid - 1, width: s.w, height: 2)), with: .color(color))
                }
                if !s.current {     // struck through: a later take replaces it
                    ctx.stroke(Path { p in p.move(to: CGPoint(x: s.x - 2, y: mid)); p.addLine(to: CGPoint(x: s.x + s.w + 2, y: mid)) },
                               with: .color(.secondary.opacity(0.7)), lineWidth: 1)
                    ctx.draw(Text("›").font(.system(size: 11)).foregroundStyle(.tertiary),
                             at: CGPoint(x: s.x + s.w + 7, y: mid), anchor: .center)
                }
                if playing == s.index {
                    let px = s.x + s.w * min(1, max(0, progress))
                    ctx.fill(Path(CGRect(x: px - 1, y: 0, width: 2, height: size.height)), with: .color(.primary))
                }
            }
            if let cur = slots.last {
                var label = String(format: "%.1f s", cur.t1 - cur.t0)
                if takes.count > 1 { label += "  ·  take \(takes.count)" }
                ctx.draw(Text(label).font(.system(size: 11)).foregroundStyle(.secondary),
                         at: CGPoint(x: labelX, y: mid), anchor: .leading)
            }
        }
        .frame(height: 30)
        .contentShape(Rectangle())
        .onTapGesture(count: 1, coordinateSpace: .local) { pt in
            if m.isRecording { if let w0 = item.w0 { m.setCursor(w0) }; return }
            let (slots, _, _) = TakeLayout.slots(shown, width: .infinity, liveEnd: nil)
            if let hit = slots.last(where: { Double(pt.x) >= $0.x - 4 }) { m.playTake(item: item.id, index: hit.index) }
        }
        .help(takes.count > 1 ? "Last take wins: grey takes were replaced. Click a take to hear it."
                              : "Click to hear this take.")
    }

    /// Takes with edges snapped to the voiced audio.
    var shown: [Take] { takes.map { m.snapped($0) } }

    /// While this line is being read, its current take grows up to "now".
    var liveEnd: Double? {
        guard m.phase == .recording, m.currentItem == item.id, let last = takes.last,
              last.session == m.liveSession, m.elapsed - last.t1 < 3.0 else { return nil }
        return m.elapsed
    }
}
