import Foundation

/// One recognized word with absolute session time (seconds).
struct ASRWord: Equatable {
    var raw: String
    var w: String
    var t0: Double
    var t1: Double
}

/// whisper-server verbose_json -> words with absolute times.
/// Sub-word tokens ("don" + "'t") are merged, punctuation and [tags] dropped. Word onsets come from
/// DTW (`t_dtw`, centiseconds) when the server has it; a word ends where the next begins (≤ 0.5 s).
func parseWhisperWords(_ obj: [String: Any], offset: Double) -> [ASRWord] {
    var out: [ASRWord] = []
    var dtw = false
    for seg in obj["segments"] as? [[String: Any]] ?? [] {
        for tok in seg["words"] as? [[String: Any]] ?? [] {
            guard let raw = tok["word"] as? String,
                  var s = (tok["start"] as? NSNumber)?.doubleValue,
                  var e = (tok["end"] as? NSNumber)?.doubleValue else { continue }
            if let td = (tok["t_dtw"] as? NSNumber)?.doubleValue, td >= 0 {
                dtw = true
                s = td / 100
                e = s + 0.2
            }
            let trimmed = raw.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty || "[(<".contains(trimmed.first!) { continue }
            let n = normWord(trimmed)
            if !raw.hasPrefix(" "), var last = out.last, offset + s - last.t1 < 0.08 {
                if n.isEmpty { continue }                 // trailing punctuation: leave the word's end alone
                last.raw += trimmed
                last.w = normWord(last.raw)
                last.t1 = offset + e
                out[out.count - 1] = last
                continue
            }
            if n.isEmpty { continue }
            out.append(ASRWord(raw: trimmed, w: n, t0: offset + s, t1: offset + e))
        }
    }
    if dtw {
        for k in out.indices {
            let next = k + 1 < out.count ? out[k + 1].t0 : out[k].t0 + 0.35
            out[k].t1 = max(out[k].t0 + 0.08, min(next - 0.02, out[k].t0 + 0.5))
        }
    }
    return out
}

/// A stretch of one session's audio that reads one script line.
struct Take: Codable, Equatable {
    var session: String
    var t0: Double
    var t1: Double
}

/// What Booth.app saves next to each session's audio (sessions/<ts>/live_align.json).
struct SavedAlign: Codable {
    var version = 1
    var takes: [String: [[Double]]]          // item id -> [[t0, t1], ...] in reading order
}

/// Live, display-only alignment: puts each rolling-window transcript onto the script and keeps,
/// per line, the takes heard so far (last one current). The real edit is still decided at build time.
final class LiveAligner {
    let words: [String]
    let wordItem: [Int]
    /// A word its own line says more than once ("a long day.. a long, long day"): hearing
    /// it again is no sign of a re-read, since the first time may have been placed on the other one.
    let repeatsInLine: [Bool]
    /// Per line, how many of its words it says only once.
    let uniqueInLine: [Int: Int]
    /// Reading position: script index just after the last word placed.
    var pos = 0
    let lookBehind = 60, lookAhead = 60
    /// Passes in a row with speech but no match near `pos` (reader is somewhere else entirely).
    private var misses = 0
    private(set) var takes: [Int: [Take]] = [:]
    private var obs: [Double?]
    private var session = ""
    /// Retake markers: Space (explicit) or a detected clap. Both cut the alignment; only an
    /// explicit one splits a line by itself -- a clap still needs a re-read after it.
    private var markers: [(t: Double, explicit: Bool)] = []
    /// A word heard again this much later than before counts as a re-read.
    let rereadGap = 1.5

    init(doc: ScriptDoc) {
        words = doc.words
        var wi = [Int](repeating: -1, count: doc.words.count)
        for it in doc.items where it.kind == "say" {
            if let a = it.w0, let b = it.w1, a < b, b <= wi.count { for j in a..<b { wi[j] = it.id } }
        }
        wordItem = wi
        var perLine: [Int: [String: Int]] = [:]
        for (j, id) in wi.enumerated() where id >= 0 { perLine[id, default: [:]][doc.words[j], default: 0] += 1 }
        repeatsInLine = wi.enumerated().map { j, id in id >= 0 && (perLine[id]?[doc.words[j]] ?? 0) > 1 }
        var unique: [Int: Int] = [:]
        for (j, id) in wi.enumerated() where id >= 0 && !repeatsInLine[j] { unique[id, default: 0] += 1 }
        uniqueInLine = unique
        obs = [Double?](repeating: nil, count: doc.words.count)
    }

    func beginSession(_ name: String) {
        session = name
        obs = [Double?](repeating: nil, count: words.count)
        markers = []
    }

    /// Retake signal at session time t: Space (explicit) or a detected clap.
    func mark(_ t: Double, explicit: Bool = true) { markers.append((t, explicit)) }

    /// Add a saved session's takes (call in chronological order).
    func load(session s: String, saved: SavedAlign) {
        for (k, spans) in saved.takes {
            guard let id = Int(k) else { continue }
            for sp in spans where sp.count == 2 {
                takes[id, default: []].append(Take(session: s, t0: sp[0], t1: sp[1]))
            }
        }
    }

    func saved(session s: String) -> SavedAlign {
        var out: [String: [[Double]]] = [:]
        for (id, ts) in takes {
            let mine = ts.filter { $0.session == s }.map { [($0.t0 * 1000).rounded() / 1000, ($0.t1 * 1000).rounded() / 1000] }
            if !mine.isEmpty { out[String(id)] = mine }
        }
        return SavedAlign(takes: out)
    }

    /// Feed one recognition pass over the window starting at `windowStart`.
    /// Returns true when any line's takes changed.
    @discardableResult
    func ingest(_ asr: [ASRWord], windowStart: Double) -> Bool {
        // words at the very start of the window are often cut off and mistimed
        let usable = asr.filter { $0.t0 >= windowStart + 0.4 }
        guard !usable.isEmpty else { return false }
        let toks = usable.map(\.w)
        // a retake marker between two words: nothing before it continues into what follows
        var breaks = Set<Int>()
        for i in 1..<max(1, usable.count) where markers.contains(where: { $0.t >= usable[i - 1].t1 - 0.05 && $0.t <= usable[i].t0 + 0.05 }) {
            breaks.insert(i + 1)                       // DP row of word i (1-based)
        }
        var found = locate(toks, breaks: breaks).flatMap { $0.score >= 5 && $0.pairs.count >= 3 ? $0 : nil }
        if found == nil && toks.count >= 6 {
            misses += 1
            // lost (started reading elsewhere without clicking the line): search the whole script,
            // demanding a long, solid match since nearness no longer helps
            if misses >= 2, let g = locate(toks, breaks: breaks, global: true), g.score >= 10, g.pairs.count >= 6 { found = g }
        }
        guard let (pairs, end, _) = found else { return false }
        misses = 0
        pos = end

        struct Hit { let j: Int; let t0: Double; let t1: Double; let kind: Int; let prev: Double }   // kind 0 new, 1 seen, 2 heard again
        var byItem: [Int: [Hit]] = [:]
        for (ai, j) in pairs {
            let w = usable[ai], it = wordItem[j]
            guard it >= 0 else { continue }
            var kind = 0
            if let prev = obs[j] { kind = w.t0 > prev + rereadGap ? 2 : 1 }
            byItem[it, default: []].append(Hit(j: j, t0: w.t0, t1: w.t1, kind: kind, prev: obs[j] ?? -1))
        }
        var changed = false
        for (it, hits) in byItem {
            var list = takes[it] ?? []
            let fresh = hits.filter { $0.kind != 1 }
            if fresh.isEmpty {
                // only words we'd already placed: let the end settle, nothing else
                if var t = list.last, t.session == session, let e = hits.map(\.t1).max(), e > t.t1, e - t.t1 < 1.0 {
                    t.t1 = e
                    list[list.count - 1] = t
                    takes[it] = list
                    changed = true
                }
                continue
            }
            let f0 = fresh.map(\.t0).min()!
            let f1 = hits.filter { $0.t0 >= f0 - 0.01 }.map(\.t1).max()!
            var split = true
            if let last = list.last, last.session == session {
                // words heard again since this take began mean the line is being read again --
                // at least two of them (one stray word, e.g. a sigh heard as "oh", isn't a retake),
                // and the new reading has to start after the old one ended
                let lineWords = hits.isEmpty ? 0 : (uniqueInLine[it] ?? 0)
                let again = fresh.filter { $0.kind == 2 && $0.prev >= last.t0 - 0.3 && !repeatsInLine[$0.j] }.count
                // The old take may run past f0 only on a guess from an earlier window (the restart's
                // first word placed later in the line); words re-confirmed where they were heard before
                // mean the old reading really does go on there (a phrase the line repeats).
                let confirmedAfter = hits.contains { $0.kind == 1 && abs($0.t0 - $0.prev) < 0.3 && $0.t0 >= f0 && $0.t0 < last.t1 }
                let reread = lineWords > 0 && again >= min(2, lineWords) && (f0 >= last.t1 - 0.3 || !confirmedAfter)
                let marked = f0 - last.t1 > 0.3 && markers.contains { $0.explicit && $0.t > last.t1 - 0.2 && $0.t < f0 }
                split = reread || marked
            }
            if split {
                // a blip (a word or two placed here by mistake) isn't worth keeping as a replaced take
                if let last = list.last, last.session == session, last.t1 - last.t0 < 0.7 { list.removeLast() }
                if var last = list.last, last.session == session, last.t1 > f0 - 0.05 {
                    last.t1 = max(last.t0 + 0.1, f0 - 0.05)          // it ended where the new reading began
                    list[list.count - 1] = last
                }
                list.append(Take(session: session, t0: f0, t1: f1))
            } else {
                var t = list[list.count - 1]
                t.t0 = min(t.t0, f0)
                t.t1 = max(t.t1, f1)
                list[list.count - 1] = t
            }
            // One line can't be read twice at once: an earlier take of this session that the current
            // one overlaps was a misplacement (e.g. a phrase the script repeats), so drop it.
            let cur = list[list.count - 1]
            list = list.enumerated().filter { k, t in
                k == list.count - 1 || t.session != cur.session
                    || max(0, min(t.t1, cur.t1) - max(t.t0, cur.t0)) < 0.4 * max(0.05, t.t1 - t.t0)
            }.map(\.element)
            takes[it] = list
            changed = true
        }
        for (ai, j) in pairs { obs[j] = usable[ai].t0 }
        return changed
    }

    /// Local (Smith–Waterman) alignment of the recognized words against the script around `pos`.
    /// It must reach the newest word (that's "now") but may start anywhere, so a flubbed attempt
    /// before a retake simply falls outside it. Among equally good places, nearer `pos` wins
    /// (going forward costs more than going back: retakes jump back, readers rarely skip ahead).
    /// Returns (asr index, script index) pairs in order, the new position, and the raw score.
    func locate(_ a: [String], breaks: Set<Int> = [], global: Bool = false) -> (pairs: [(Int, Int)], end: Int, score: Double)? {
        let m = a.count
        let lo = global ? 0 : max(0, min(pos, words.count) - lookBehind)
        let hi = global ? words.count : min(words.count, pos + lookAhead)
        guard m > 0, lo < hi else { return nil }
        let A = a.map { Array($0.utf8) }
        let S = words[lo..<hi].map { Array($0.utf8) }
        let n = S.count, W = n + 1
        var H = [Double](repeating: 0, count: (m + 1) * W)
        var B = [UInt8](repeating: 0, count: (m + 1) * W)       // 0 start, 1 pair, 2 skip asr, 3 skip script
        var simC = [Double](repeating: .nan, count: (m + 1) * W)
        func sim(_ i: Int, _ j: Int) -> Double {
            let k = i * W + j
            if simC[k].isNaN {
                let r = fuzzRatio(A[i - 1], S[j - 1])
                simC[k] = r >= 80 ? 2.0 : (r >= 60 ? 0.8 : -1.0)
            }
            return simC[k]
        }
        let gap = 0.7
        for i in 1...m {
            let cut = breaks.contains(i)
            for j in 1...n {
                var best = 0.0, b: UInt8 = 0
                let d = (cut ? 0 : H[(i - 1) * W + j - 1]) + sim(i, j); if d > best { best = d; b = 1 }
                let u = (cut ? 0 : H[(i - 1) * W + j]) - gap; if u > best { best = u; b = 2 }
                let l = H[i * W + j - 1] - gap; if l > best { best = l; b = 3 }
                H[i * W + j] = best
                B[i * W + j] = b
            }
        }
        var bj = 0, bv = -Double.infinity
        for j in 1...n where H[m * W + j] > 0 && B[m * W + j] != 3 {
            let e = lo + j
            let prior = global ? 0 : -0.06 * Double(max(0, e - (pos + 10))) - 0.03 * Double(max(0, (pos - 3) - e))
            if H[m * W + j] + prior > bv { bv = H[m * W + j] + prior; bj = j }
        }
        guard bj > 0 else { return nil }
        var pairs: [(Int, Int)] = []
        var i = m, j = bj
        while i > 0 && j > 0 {
            switch B[i * W + j] {
            case 1:
                if sim(i, j) > 0 { pairs.append((i - 1, lo + j - 1)) }
                i -= 1; j -= 1
            case 2: i -= 1
            case 3: j -= 1
            default: i = 0
            }
        }
        return (pairs.reversed(), lo + bj, H[m * W + bj])
    }
}
