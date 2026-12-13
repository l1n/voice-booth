import AppKit
import AVFoundation
import SwiftUI

// MARK: - files written by the Python side

/// One word of the finished master (build/transcript.json). t0/t1 are master seconds; s0/s1 are
/// seconds in session `sid`'s recording, which is what edits are anchored to.
struct TWord: Codable, Equatable {
    let k: Int
    let text: String
    let t0: Double
    let t1: Double
    let sid: String
    let s0: Double
    let s1: Double
    let item: Int?
    let cut: Bool
    /// Voice the recognizer didn't transcribe (shown as "(…)").
    var unheard: Bool? = nil
}
struct TSfx: Codable { let at: Double; let role: String; let text: String; let item: Int }
struct TItem: Codable { let id: Int; let kind: String; let text: String }
struct Transcript: Codable {
    let duration: Double
    let words: [TWord]
    let sfx: [TSfx]
    let items: [TItem]
    let fx: [[String]]?
}
struct OutroInfo: Codable, Equatable { let at: Double; let dur: Double; let replaced: [Double]? }
struct VoiceQ: Codable { let f0_median: Double?; let f0_p5: Double?; let f0_p95: Double?; let hnr_db: Double?; let cpps_db: Double? }
struct MicReport: Codable {
    struct Low: Codable { let release_db: Double?; let raw_db: Double?; let after_db: Double?; let corner_hz: Double? }
    struct Noise: Codable { let release_snr_db: Double?; let raw_snr_db: Double?; let nr_db: Double? }
    struct Raw: Codable { let voice: VoiceQ? }
    let low_end: Low?
    let noise: Noise?
    let raw: Raw?
    let processed_voice: VoiceQ?
}
struct EQReport: Codable { let before_db: Double?; let after_db: Double? }
struct RenderInfo: Codable {
    let profile: String?
    let profile_amount: Double?
    let outro: OutroInfo?
    let ops: [EditOp]?
    let duration: Double?
    let mic: MicReport?
    let eq: EQReport?
}

/// An edit in <project>/edits.json (see src/booth/edits.py).
struct EditOp: Codable, Equatable {
    var id: String
    var op: String
    var sid: String? = nil
    var t0: Double? = nil
    var t1: Double? = nil
    var t: Double? = nil
    var fx: String? = nil
    var text: String? = nil
    var at: String? = nil

    func covers(_ w: TWord) -> Bool {
        guard let sid, sid == w.sid, let t0, let t1 else { return false }
        let mid = (w.s0 + w.s1) / 2
        return mid >= t0 && mid <= t1
    }
}
struct EditsFile: Codable { var version = 1; var ops: [EditOp] }

// MARK: - model

@MainActor
final class EditorModel: NSObject, ObservableObject {
    @Published private(set) var transcript: Transcript?
    @Published private(set) var ops: [EditOp] = []
    @Published private(set) var render: RenderInfo?
    @Published private(set) var version = 0              // bumps whenever the text must be rebuilt
    @Published private(set) var selected: [Int] = []     // word indices
    @Published private(set) var playing = false
    @Published private(set) var playhead: Double = 0
    /// Playback speed for relistening (pitch kept). Remembered between launches.
    @Published var rate: Float = EditorModel.savedRate {
        didSet { UserDefaults.standard.set(rate, forKey: "playbackRate"); player?.rate = rate }
    }
    static let rates: [Float] = [1, 1.25, 1.5, 1.75, 2]
    private static var savedRate: Float {
        let r = UserDefaults.standard.float(forKey: "playbackRate")
        return rates.contains(r) ? r : 1
    }
    @Published var status = ""
    @Published private(set) var profiles: [String] = []
    @Published private(set) var profile: String?
    @Published private(set) var profileAmount: Double = 1
    @Published private(set) var profileHasOutro = false
    /// The profile's own voice measures (Praat), to compare a render against.
    @Published private(set) var profileVoice: VoiceQ?

    let root: URL
    private(set) var projectDir: URL?
    weak var textView: NSTextView?
    /// Runs `booth` (set by AppModel).
    var runBooth: (([String]) async -> (Int32, String, String))?
    var projectName: String? { projectDir?.lastPathComponent }

    private var player: AVAudioPlayer?
    private var timer: Timer?
    private var stopAt: Double?
    private var skips: [(Double, Double)] = []
    private var lastHighlight: NSRange?
    /// Text ranges of each word in the text view (words merged by a text correction share one).
    private(set) var wordRanges: [Int: NSRange] = [:]
    private var spans: [ClosedRange<Int>] = []

    init(root: URL) { self.root = root }

    var words: [TWord] { transcript?.words ?? [] }
    var fxList: [(String, String)] { (transcript?.fx ?? []).compactMap { $0.count == 2 ? ($0[0], $0[1]) : nil } }
    func fxLabel(_ k: String) -> String { fxList.first { $0.0 == k }?.1 ?? k }

    // MARK: loading / saving

    func load(projectDir: URL?) {
        stop()
        self.projectDir = projectDir
        selected = []
        guard let p = projectDir else { transcript = nil; ops = []; render = nil; version += 1; return }
        let dec = JSONDecoder()
        transcript = (try? Data(contentsOf: p.appendingPathComponent("build/transcript.json")))
            .flatMap { try? dec.decode(Transcript.self, from: $0) }
        render = (try? Data(contentsOf: p.appendingPathComponent("build/render.json")))
            .flatMap { try? dec.decode(RenderInfo.self, from: $0) }
        ops = (try? Data(contentsOf: p.appendingPathComponent("edits.json")))
            .flatMap { try? dec.decode(EditsFile.self, from: $0) }?.ops ?? []
        loadProfiles()
        version += 1
    }

    func loadProfiles() {
        let dir = root.appendingPathComponent("profiles")
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []
        profiles = names.filter { $0.hasSuffix(".json") }.map { String($0.dropLast(5)) }.sorted()
        let meta = projectDir.flatMap { try? Data(contentsOf: $0.appendingPathComponent("project.json")) }
            .flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        profile = meta["profile"] as? String
        profileAmount = (meta["profile_amount"] as? NSNumber)?.doubleValue ?? 1
        let pdata = profile.flatMap { try? Data(contentsOf: dir.appendingPathComponent("\($0).json")) }
        let pobj = pdata.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        profileHasOutro = pobj?["outro"] != nil
        profileVoice = (pobj?["voice"]).flatMap { try? JSONSerialization.data(withJSONObject: $0) }
            .flatMap { try? JSONDecoder().decode(VoiceQ.self, from: $0) }
    }

    func setProfile(_ name: String?, amount: Double? = nil) {
        guard let proj = projectName else { return }
        var args = ["profile", "use", proj, name ?? "none"]
        if let amount { args += ["--amount", String(format: "%.2f", amount)] }
        Task {
            let (code, _, err) = await runBooth?(args) ?? (-1, "", "")
            if code != 0 { status = "Couldn't set the mic profile: \(err.suffix(200))" }
            loadProfiles()
            version += 1
        }
    }

    func flush() { if projectDir != nil && !ops.isEmpty { save() } }

    private func save() {
        guard let p = projectDir else { return }
        let enc = JSONEncoder()
        enc.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let d = try? enc.encode(EditsFile(ops: ops)) {
            try? d.write(to: p.appendingPathComponent("edits.json"), options: .atomic)
        }
    }

    /// Every change goes through here: saved immediately, undoable (⌘Z).
    func setOps(_ new: [EditOp], _ name: String) {
        let old = ops
        guard new != old else { return }
        if let um = textView?.window?.undoManager {
            um.registerUndo(withTarget: self) { t in MainActor.assumeIsolated { t.setOps(old, name) } }
            um.setActionName(name)
        }
        ops = new
        save()
        version += 1
    }

    /// Edits not yet in the master (needs Apply).
    var pending: Int {
        let applied = render?.ops ?? []
        let a = Set(applied.map(opKey)), b = Set(ops.map(opKey))
        var n = a.symmetricDifference(b).count
        if (render?.profile ?? nil) != profile || abs((render?.profile_amount ?? 1) - profileAmount) > 0.005 && profile != nil { n += 1 }
        return n
    }
    private func opKey(_ o: EditOp) -> String {
        [o.op, o.sid ?? "", o.t0.map { String(format: "%.3f", $0) } ?? "", o.t1.map { String(format: "%.3f", $0) } ?? "",
         o.t.map { String(format: "%.3f", $0) } ?? "", o.fx ?? "", o.text ?? "", o.at ?? ""].joined(separator: "|")
    }

    func revert() { setOps(render?.ops ?? [], "Revert to Last Render") }

    /// What the last render did to match the mic profile, one line each (for the Mic menu).
    var profileReport: [String] {
        guard let r = render, r.profile != nil, r.profile == profile else { return [] }
        var out: [String] = []
        func f(_ v: Double?, _ fmt: String = "%.1f") -> String { v.map { String(format: fmt, $0) } ?? "–" }
        if let e = r.eq { out.append("EQ: \(f(e.before_db)) → \(f(e.after_db)) dB away from the release's balance") }
        if let l = r.mic?.low_end {
            out.append("Bass roll-off: high-pass at \(f(l.corner_hz, "%.0f")) Hz — below-voice energy \(f(l.raw_db, "%+.0f")) → \(f(l.after_db, "%+.0f")) dB (release \(f(l.release_db, "%+.0f")))")
        }
        if let n = r.mic?.noise {
            out.append("Denoise \(f(n.nr_db, "%.0f")) dB — SNR \(f(n.raw_snr_db, "%.0f")) dB (release \(f(n.release_snr_db, "%.0f")))")
        }
        let raw = r.mic?.raw?.voice, pro = r.mic?.processed_voice, rel = profileVoice
        if raw?.hnr_db != nil || pro?.hnr_db != nil {
            out.append("HNR raw \(f(raw?.hnr_db)) · processed \(f(pro?.hnr_db)) · release \(f(rel?.hnr_db)) dB")
        }
        if raw?.cpps_db != nil || pro?.cpps_db != nil {
            out.append("CPPS raw \(f(raw?.cpps_db)) · processed \(f(pro?.cpps_db)) · release \(f(rel?.cpps_db)) dB")
        }
        if let a = raw?.f0_median, let b = rel?.f0_median {
            out.append("Pitch median \(f(a, "%.0f")) Hz here · \(f(b, "%.0f")) Hz in the release")
        }
        return out
    }

    // MARK: word state

    func isCut(_ w: TWord) -> Bool { ops.contains { $0.op == "cut" && $0.covers(w) } }
    func fxOf(_ w: TWord) -> String? { ops.last { $0.op == "fx" && $0.covers(w) }?.fx }
    func textOp(_ w: TWord) -> EditOp? { ops.last { $0.op == "text" && $0.covers(w) } }
    var outroOp: EditOp? { ops.last { $0.op == "outro" } }

    // MARK: selection

    func selectionChanged(_ r: NSRange) {
        guard let ts = textView?.textStorage, ts.length > 0 else { selected = []; return }
        var lo = Int.max, hi = Int.min
        let probe = r.length > 0 ? r : NSRange(location: max(0, min(r.location, ts.length - 1)), length: 1)
        ts.enumerateAttribute(.boothSpan, in: probe) { v, _, _ in
            if let i = (v as? NSNumber)?.intValue, i < spans.count { lo = min(lo, spans[i].lowerBound); hi = max(hi, spans[i].upperBound) }
        }
        if r.length == 0 && lo == Int.max, r.location > 0 {   // caret just after a word
            ts.enumerateAttribute(.boothSpan, in: NSRange(location: r.location - 1, length: 1)) { v, _, _ in
                if let i = (v as? NSNumber)?.intValue, i < spans.count { lo = spans[i].lowerBound; hi = spans[i].upperBound }
            }
        }
        selected = lo <= hi ? Array(lo...hi) : []
        if r.length == 0, playing, let f = selected.first { seek(to: words[f].t0) }
    }

    /// Select words by index (tests, menu actions).
    func select(_ idx: [Int]) {
        guard let a = idx.min(), let b = idx.max(), let ra = wordRanges[a], let rb = wordRanges[b] else { selected = idx; return }
        let r = NSRange(location: ra.location, length: NSMaxRange(rb) - ra.location)
        textView?.setSelectedRange(r)
        selected = Array(a...b)
    }

    var selectionSummary: String {
        guard let a = selected.first, let b = selected.last else { return "" }
        let n = selected.count
        let live = selected.filter { !words[$0].cut }
        let dur = live.isEmpty ? 0 : words[live.last!].t1 - words[live.first!].t0
        return "\(n) word\(n == 1 ? "" : "s") · \(timeString(words[a].t0))\(n > 1 ? String(format: " · %.1f s", dur) : "")"
            + (a == b ? "" : "")
    }

    // MARK: edits

    /// Source range of a run of words (one session), padded into the gaps around it but never
    /// past the middle of a gap, so neighbouring words stay whole.
    private func sourceRange(_ run: [TWord], padBefore: Double, padAfter: Double) -> (Double, Double) {
        let first = run.first!, last = run.last!
        let others = words.filter { $0.sid == first.sid && !run.contains($0) }
        // neighbours by start time: recognizer word times can overlap by a few tens of ms
        let prev = others.filter { $0.s0 < first.s0 }.max { $0.s0 < $1.s0 }
        let next = others.filter { $0.s0 > last.s0 }.min { $0.s0 < $1.s0 }
        var a = first.s0 - padBefore, b = last.s1 + padAfter
        if let prev { a = max(a, min(first.s0, (prev.s1 + first.s0) / 2)) }
        if let next { b = min(b, max(last.s1, (last.s1 + next.s0) / 2)) }
        return ((a * 1000).rounded() / 1000, (b * 1000).rounded() / 1000)
    }

    /// Group word indices into runs that are contiguous in their session's recording.
    private func runs(_ idx: [Int]) -> [[TWord]] {
        let chosen = Set(idx)
        var out: [[TWord]] = []
        for sid in Set(idx.map { words[$0].sid }).sorted() {
            let same = words.indices.filter { words[$0].sid == sid }.sorted { words[$0].s0 < words[$1].s0 }
            var cur: [TWord] = []
            for i in same {
                if chosen.contains(i) { cur.append(words[i]) }
                else if !cur.isEmpty { out.append(cur); cur = [] }
            }
            if !cur.isEmpty { out.append(cur) }
        }
        return out
    }

    private func newID(_ p: String) -> String { p + String(UInt32.random(in: 0...UInt32.max), radix: 36) }

    /// Rewrite the ops of one kind from a per-word assignment, keeping ops that touch none of
    /// the words in this transcript (e.g. on a take that isn't used right now).
    private func regenerate(_ kind: String, assign: [Int: String], padBefore: Double, padAfter: Double,
                            make: (String, (Double, Double), String) -> EditOp) -> [EditOp] {
        var keep = ops.filter { o in o.op != kind || !words.contains { o.covers($0) } }
        for value in Set(assign.values).sorted() {
            for run in runs(assign.filter { $0.value == value }.map(\.key)) {
                keep.append(make(value, sourceRange(run, padBefore: padBefore, padAfter: padAfter), run[0].sid))
            }
        }
        return keep
    }

    /// Cut the selection, or restore it if it's all cut already. (⌫)
    func toggleCut() {
        guard !selected.isEmpty else { return }
        let restoring = selected.allSatisfy { isCut(words[$0]) }
        var cut = Set(words.indices.filter { isCut(words[$0]) })
        if restoring { cut.subtract(selected) } else { cut.formUnion(selected) }
        let new = regenerate("cut", assign: Dictionary(uniqueKeysWithValues: cut.map { ($0, "cut") }),
                             padBefore: 0.06, padAfter: 0.12) { _, r, sid in
            EditOp(id: newID("c"), op: "cut", sid: sid, t0: r.0, t1: r.1)
        }
        setOps(new, restoring ? "Restore" : "Cut")
    }

    func setFX(_ name: String?) {
        guard !selected.isEmpty else { return }
        var assign: [Int: String] = [:]
        for i in words.indices { if let f = fxOf(words[i]) { assign[i] = f } }
        for i in selected { assign[i] = name }
        let new = regenerate("fx", assign: assign, padBefore: 0.03, padAfter: 0.15) { f, r, sid in
            EditOp(id: newID("f"), op: "fx", sid: sid, t0: r.0, t1: r.1, fx: f)
        }
        setOps(new, name.map { fxLabel($0) } ?? "Remove Effect")
    }

    /// Replace the selection's text (display only: a transcript correction). Empty removes it.
    func setText(_ text: String) {
        guard let runs = Optional(runs(selected)), !runs.isEmpty else { return }
        var new = ops.filter { o in o.op != "text" || !selected.contains { o.covers(words[$0]) } }
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty {
            // one op per recording run; the text goes on the first
            for (k, run) in runs.enumerated() {
                let r = sourceRange(run, padBefore: 0.0, padAfter: 0.0)
                new.append(EditOp(id: newID("t"), op: "text", sid: run[0].sid, t0: r.0, t1: r.1, text: k == 0 ? t : ""))
            }
        }
        setOps(new, "Edit Text")
    }

    func setOutro(here: Bool = false, at: String? = nil) {
        var new = ops.filter { $0.op != "outro" }
        if here, let f = selected.first {
            new.append(EditOp(id: newID("o"), op: "outro", sid: words[f].sid, t: words[f].s0))
        } else if let at {
            new.append(EditOp(id: newID("o"), op: "outro", at: at))
        }
        setOps(new, "Outro")
    }

    func promptForText() {
        guard !selected.isEmpty else { return }
        let a = NSAlert()
        a.messageText = "Edit text"
        a.informativeText = "Corrects the transcript (what you see here and in the report). The audio isn't changed."
        let f = NSTextField(frame: NSRect(x: 0, y: 0, width: 360, height: 24))
        f.stringValue = textOp(words[selected[0]])?.text ?? selected.map { words[$0].text }.joined(separator: " ")
        a.accessoryView = f
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = f
        if a.runModal() == .alertFirstButtonReturn { setText(f.stringValue) }
    }

    // MARK: playback (the last master; edits not applied yet are skipped where possible)

    var masterURL: URL? {
        guard let p = projectDir else { return nil }
        for f in ["master.mp3", "master.wav", "master.opus"] {
            let u = p.appendingPathComponent("build/\(f)")
            if FileManager.default.fileExists(atPath: u.path) { return u }
        }
        return nil
    }

    func togglePlay() {
        if playing { stop(); return }
        let live = selected.filter { !words[$0].cut }
        if live.count > 1 { play(from: words[live.first!].t0 - 0.15, to: words[live.last!].t1 + 0.4) }
        else if let f = live.first { play(from: words[f].t0 - 0.15, to: nil) }
        else { play(from: playhead, to: nil) }
    }

    func play(from t: Double, to end: Double?) {
        stop()
        guard let u = masterURL, let p = try? AVAudioPlayer(contentsOf: u) else { status = "No master to play yet."; return }
        // pending cuts: jump over them
        var sk: [(Double, Double)] = []
        for w in words where !w.cut && isCut(w) {
            if let l = sk.last, w.t0 - l.1 < 0.3 { sk[sk.count - 1].1 = w.t1 + 0.03 } else { sk.append((w.t0 - 0.03, w.t1 + 0.03)) }
        }
        skips = sk
        stopAt = end
        p.enableRate = true
        p.rate = rate
        p.currentTime = max(0, t)
        p.play()
        player = p
        playing = true
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
    }

    private func tick() {
        guard let p = player else { return }
        var now = p.currentTime
        if let s = skips.first(where: { now >= $0.0 && now < $0.1 }) { p.currentTime = s.1; now = s.1 }
        playhead = now
        if !p.isPlaying || (stopAt.map { now >= $0 } ?? false) { stop(); return }
        highlight(at: now)
    }

    func seek(to t: Double) { player?.currentTime = max(0, t - 0.1); stopAt = nil }

    /// One step faster (+1) or slower (-1) through `rates`.
    func stepRate(_ dir: Int) {
        let i = EditorModel.rates.firstIndex(of: rate) ?? 0
        rate = EditorModel.rates[max(0, min(EditorModel.rates.count - 1, i + dir))]
    }

    func stop() {
        timer?.invalidate(); timer = nil
        player?.stop(); player = nil
        if playing { playing = false }
        highlight(at: nil)
    }

    private func highlight(at t: Double?) {
        guard let tv = textView, let lm = tv.layoutManager else { return }
        if let r = lastHighlight, NSMaxRange(r) <= (tv.textStorage?.length ?? 0) {
            lm.removeTemporaryAttribute(.backgroundColor, forCharacterRange: r)
        }
        lastHighlight = nil
        guard let t, let i = words.lastIndex(where: { !$0.cut && $0.t0 <= t + 0.02 }), t < words[i].t1 + 0.6,
              let r = wordRanges[i] else { return }
        lm.addTemporaryAttribute(.backgroundColor, value: NSColor.systemYellow.withAlphaComponent(0.45), forCharacterRange: r)
        lastHighlight = r
        tv.scrollRangeToVisible(r)
    }

    /// Audition an effect on the selection (from the raw recording, before anything is applied).
    func preview(_ fx: String) {
        guard let run = runs(selected.filter { !words[$0].cut }).first, let proj = projectName,
              let p = projectDir else { return }
        let r = sourceRange(run, padBefore: 0.03, padAfter: 0.15)
        let out = p.appendingPathComponent("build/preview.wav")
        stop()
        status = "Rendering a preview of \(fxLabel(fx).lowercased())…"
        Task {
            let (code, _, err) = await runBooth?(["fx-preview", proj, "--sid", run[0].sid, "--t0", String(r.0),
                                                  "--t1", String(r.1), "--fx", fx, "--out", out.path]) ?? (-1, "", "")
            status = ""
            guard code == 0, let pl = try? AVAudioPlayer(contentsOf: out) else {
                status = "Preview failed: \(err.suffix(200))"; return
            }
            pl.play()
            player = pl
        }
    }

    // MARK: context menu

    func contextMenu() -> NSMenu {
        let m = NSMenu()
        m.autoenablesItems = false
        guard !selected.isEmpty else {
            m.addItem(withTitle: "Select some words first", action: nil, keyEquivalent: "").isEnabled = false
            return m
        }
        let n = selected.count
        let ws = "\(n) word\(n == 1 ? "" : "s")"
        m.addItem(BlockItem("Play Selection", key: " ") { [weak self] in self?.togglePlay() })
        m.addItem(.separator())
        if selected.allSatisfy({ isCut(words[$0]) }) {
            m.addItem(BlockItem("Restore \(ws)", key: "\u{8}") { [weak self] in self?.toggleCut() })
        } else {
            m.addItem(BlockItem("Cut \(ws)", key: "\u{8}") { [weak self] in self?.toggleCut() })
        }
        m.addItem(BlockItem("Edit Text…", key: "\r") { [weak self] in self?.promptForText() })
        if selected.contains(where: { textOp(words[$0]) != nil }) {
            m.addItem(BlockItem("Undo Text Correction") { [weak self] in self?.setText("") })
        }
        m.addItem(.separator())
        let fxm = NSMenu(), pvm = NSMenu()
        let current = Set(selected.compactMap { fxOf(words[$0]) })
        for (k, label) in fxList {
            let it = BlockItem(label) { [weak self] in self?.setFX(k) }
            it.state = current == [k] ? .on : .off
            fxm.addItem(it)
            pvm.addItem(BlockItem(label) { [weak self] in self?.preview(k) })
        }
        let fxItem = NSMenuItem(title: "Effect", action: nil, keyEquivalent: ""); fxItem.submenu = fxm
        let pvItem = NSMenuItem(title: "Preview Effect", action: nil, keyEquivalent: ""); pvItem.submenu = pvm
        m.addItem(fxItem); m.addItem(pvItem)
        if !current.isEmpty { m.addItem(BlockItem("Remove Effect") { [weak self] in self?.setFX(nil) }) }
        m.addItem(.separator())
        let om = NSMenu()
        let o = outroOp
        let items: [(String, Bool, () -> Void)] = [
            ("Replace my recorded sign-off, else at the end", o == nil, { [weak self] in self?.setOutro() }),
            ("At the end", o?.at == "end", { [weak self] in self?.setOutro(at: "end") }),
            ("Here (at “\(words[selected[0]].text)”)", o?.sid != nil, { [weak self] in self?.setOutro(here: true) }),
            ("No outro", o?.at == "off", { [weak self] in self?.setOutro(at: "off") }),
        ]
        for (t, on, f) in items { let it = BlockItem(t, block: f); it.state = on ? .on : .off; it.isEnabled = profileHasOutro; om.addItem(it) }
        let oItem = NSMenuItem(title: profileHasOutro ? "Outro" : "Outro (pick a mic profile with one)", action: nil, keyEquivalent: "")
        oItem.submenu = om
        m.addItem(oItem)
        return m
    }

    // MARK: text

    func buildText() -> NSAttributedString {
        let out = NSMutableAttributedString()
        wordRanges = [:]
        spans = []
        guard let tr = transcript else { return out }
        let body = NSFont.systemFont(ofSize: 17)
        let para = NSMutableParagraphStyle()
        para.lineSpacing = 5
        para.paragraphSpacing = 14
        let base: [NSAttributedString.Key: Any] = [.font: body, .foregroundColor: NSColor.labelColor, .paragraphStyle: para]
        let tag: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 12, weight: .medium),
                                                 .foregroundColor: NSColor.secondaryLabelColor, .paragraphStyle: para,
                                                 .baselineOffset: 2]
        let applied = render?.ops ?? []
        var sfx = tr.sfx.sorted { $0.at < $1.at }[...]
        var curItem: Int? = nil
        var i = 0
        let ws = tr.words
        func put(_ s: String, _ a: [NSAttributedString.Key: Any]) { out.append(NSAttributedString(string: s, attributes: a)) }
        while i < ws.count {
            let w = ws[i]
            if let it = w.item, it != curItem {
                if curItem != nil { put("\n", base) }
                curItem = it
            }
            while let s = sfx.first, s.at <= w.t0 + 0.05 {
                put(" ♪ \(s.role.replacingOccurrences(of: "_", with: " ")) ", tag.merging([.toolTip: "Sound effect at \(timeString(s.at)): “\(s.text)”"]) { $1 })
                put(" ", base)
                sfx = sfx.dropFirst()
            }
            // a text correction swallows the words it covers
            var j = i, shown = w.text
            if let t = textOp(w) {
                while j + 1 < ws.count, t.covers(ws[j + 1]) || (ws[j + 1].sid != w.sid && ops.contains { $0.op == "text" && $0.id != t.id && $0.text == "" && $0.covers(ws[j + 1]) }) { j += 1 }
                shown = t.text ?? ""
                if shown.isEmpty { i = j + 1; continue }
            }
            var a = base
            if w.item == nil { a[.foregroundColor] = NSColor.secondaryLabelColor; a[.toolTip] = "Not in the script" }
            if w.unheard == true {
                a[.foregroundColor] = NSColor.secondaryLabelColor
                a[.font] = NSFontManager.shared.convert(body, toHaveTrait: .italicFontMask)
                a[.toolTip] = String(format: "Voice the recognizer couldn't make out (%.1f s) — select it to play or cut it", w.s1 - w.s0)
            }
            let cutNow = isCut(w)
            if cutNow {
                a[.strikethroughStyle] = NSUnderlineStyle.single.rawValue
                a[.foregroundColor] = (w.cut ? NSColor.systemRed : NSColor.systemOrange).withAlphaComponent(0.8)
                a[.toolTip] = w.cut ? "Cut" : "Cut — not applied yet"
            } else if w.cut {
                a[.underlineStyle] = NSUnderlineStyle.single.rawValue | NSUnderlineStyle.patternDot.rawValue
                a[.underlineColor] = NSColor.systemGreen
                a[.foregroundColor] = NSColor.systemGreen
                a[.toolTip] = "Restored — not applied yet"
            }
            if let f = fxOf(w) {
                a[.backgroundColor] = fxColor(f).withAlphaComponent(0.28)
                let done = applied.contains { $0.op == "fx" && $0.fx == f && $0.covers(w) }
                a[.toolTip] = fxLabel(f) + (done ? "" : " — not applied yet")
            }
            if textOp(w) != nil {
                a[.underlineStyle] = NSUnderlineStyle.single.rawValue | NSUnderlineStyle.patternDash.rawValue
                a[.underlineColor] = NSColor.systemBlue
                a[.toolTip] = "Corrected text (heard: “\(ws[i...j].map(\.text).joined(separator: " "))”)"
            }
            a[.boothSpan] = NSNumber(value: spans.count)
            spans.append(i...j)
            let r = NSRange(location: out.length, length: (shown as NSString).length)
            put(shown, a)
            for k in i...j { wordRanges[k] = r }
            // the space carries on a highlight or strike that continues into the next word
            var sp = base
            if j + 1 < ws.count, ws[j + 1].item == w.item || ws[j + 1].item == nil {
                let nx = ws[j + 1]
                if let f = fxOf(w), fxOf(nx) == f { sp[.backgroundColor] = a[.backgroundColor] }
                if cutNow && isCut(nx) { sp[.strikethroughStyle] = a[.strikethroughStyle]; sp[.foregroundColor] = a[.foregroundColor] }
            }
            put(" ", sp)
            i = j + 1
        }
        for s in sfx { put(" ♪ \(s.role.replacingOccurrences(of: "_", with: " ")) ", tag); put(" ", base) }
        // the outro
        let o = outroOp
        var line: String?
        if o?.at == "off" { line = "no outro" }
        else if let r = render?.outro, (render?.ops ?? []).last(where: { $0.op == "outro" }) == o {
            line = "outro at \(timeString(r.at))" + (r.replaced != nil ? " — replaces the sign-off you recorded" : "")
        } else if profileHasOutro {
            line = o == nil ? "outro (replaces a recorded sign-off, else at the end)" : o?.at == "end" ? "outro at the end" : "outro at the marked word"
            line! += " — not applied yet"
        }
        if let line {
            put("\n", base)
            put(" ♪ \(line) ", tag.merging([.foregroundColor: NSColor.systemPurple]) { $1 })
        }
        return out
    }

    func fxColor(_ f: String) -> NSColor {
        let palette: [NSColor] = [.systemTeal, .systemPurple, .systemBlue, .systemPink, .systemIndigo, .systemMint,
                                  .systemBrown, .systemCyan, .systemOrange, .systemGreen]
        let i = fxList.firstIndex { $0.0 == f } ?? abs(f.hashValue)
        return palette[i % palette.count]
    }
}

extension NSAttributedString.Key {
    static let boothSpan = NSAttributedString.Key("boothSpan")
}

final class BlockItem: NSMenuItem {
    private let block: @MainActor () -> Void
    init(_ title: String, key: String = "", block: @escaping @MainActor () -> Void) {
        self.block = block
        super.init(title: title, action: #selector(fire), keyEquivalent: key)
        keyEquivalentModifierMask = []
        target = self
    }
    required init(coder: NSCoder) { fatalError() }
    @objc func fire() { MainActor.assumeIsolated { block() } }
}

// MARK: - views

final class TranscriptTextView: NSTextView {
    weak var editor: EditorModel?

    override func keyDown(with e: NSEvent) {
        guard let ed = editor, e.modifierFlags.intersection([.command, .control, .option]).isEmpty else {
            return super.keyDown(with: e)
        }
        switch e.keyCode {
        case 51, 117: MainActor.assumeIsolated { ed.toggleCut() }          // ⌫ / ⌦
        case 49: MainActor.assumeIsolated { ed.togglePlay() }              // space
        case 36, 76: MainActor.assumeIsolated { ed.promptForText() }       // return
        case 53: MainActor.assumeIsolated { ed.stop() }                    // esc
        case 30: MainActor.assumeIsolated { ed.stepRate(1) }               // ]  faster
        case 33: MainActor.assumeIsolated { ed.stepRate(-1) }              // [  slower
        default: super.keyDown(with: e)
        }
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        guard let ed = editor else { return nil }
        // right-click outside the selection selects the word under the pointer first
        let p = convert(event.locationInWindow, from: nil)
        let i = characterIndexForInsertion(at: p)
        let sel = selectedRange()
        if !(sel.length > 0 && i >= sel.location && i <= NSMaxRange(sel)), let ts = textStorage, i < ts.length {
            var eff = NSRange()
            if ts.attribute(.boothSpan, at: i, effectiveRange: &eff) != nil { setSelectedRange(eff) }
        }
        return ed.contextMenu()
    }
}

struct TranscriptView: NSViewRepresentable {
    @ObservedObject var ed: EditorModel

    final class Coordinator: NSObject, NSTextViewDelegate {
        var version = -1
        weak var ed: EditorModel?
        func textViewDidChangeSelection(_ n: Notification) {
            guard let tv = n.object as? NSTextView else { return }
            MainActor.assumeIsolated { ed?.selectionChanged(tv.selectedRange()) }
        }
    }
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSScrollView {
        let sv = NSScrollView()
        sv.hasVerticalScroller = true
        sv.drawsBackground = false
        let tv = TranscriptTextView(usingTextLayoutManager: false)
        tv.isEditable = false
        tv.isSelectable = true
        tv.isRichText = true
        tv.drawsBackground = false
        tv.textContainerInset = NSSize(width: 36, height: 24)
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.autoresizingMask = [.width]
        tv.minSize = .zero
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.textContainer?.widthTracksTextView = true
        tv.selectedTextAttributes = [.backgroundColor: NSColor.selectedTextBackgroundColor]
        tv.editor = ed
        context.coordinator.ed = ed
        tv.delegate = context.coordinator
        sv.documentView = tv
        ed.textView = tv
        return sv
    }

    func updateNSView(_ sv: NSScrollView, context: Context) {
        guard context.coordinator.version != ed.version, let tv = sv.documentView as? NSTextView,
              let ts = tv.textStorage else { return }
        context.coordinator.version = ed.version
        let sel = tv.selectedRange()
        let keep = ed.selected
        let origin = sv.contentView.bounds.origin
        ts.setAttributedString(ed.buildText())
        // keep the same words selected (their text offsets move when a correction changes the text)
        if let a = keep.first, let b = keep.last, let ra = ed.wordRanges[a], let rb = ed.wordRanges[b] {
            tv.setSelectedRange(NSRange(location: ra.location, length: NSMaxRange(rb) - ra.location))
        } else {
            tv.setSelectedRange(NSRange(location: min(sel.location, ts.length), length: 0))
        }
        sv.contentView.scroll(to: origin)
        sv.reflectScrolledClipView(sv.contentView)
    }
}

struct EditorView: View {
    @EnvironmentObject var m: AppModel
    @ObservedObject var ed: EditorModel
    @State private var amount: Double = 1

    var body: some View {
        VStack(spacing: 0) {
            if let job = m.job { JobBanner(job: job).padding(.horizontal, 14).padding(.vertical, 8); Divider() }
            toolbar.padding(.horizontal, 14).padding(.vertical, 7)
            Divider()
            if ed.transcript == nil {
                ContentUnavailableView {
                    Label(m.sessionCount == 0 ? "Nothing recorded yet" : "No editable transcript yet", systemImage: "text.word.spacing")
                } description: {
                    Text(m.sessionCount == 0 ? "Record a session, then press Build & Master."
                         : "Press Build & Master once to make the transcript you edit here.")
                }
            } else {
                TranscriptView(ed: ed)
            }
            Divider()
            HStack(spacing: 14) {
                Text(ed.status.isEmpty ? "Select words, then: ⌫ cut/restore · ↩ fix text · Space play · [ ] speed · right-click for effects & outro · ⌘Z undo" : ed.status)
                    .foregroundStyle(.secondary)
                Spacer()
                Text(ed.selectionSummary).foregroundStyle(.secondary).monospacedDigit()
            }
            .font(.callout).padding(.horizontal, 14).padding(.vertical, 5)
        }
        .onAppear { amount = ed.profileAmount }
        .onChange(of: ed.profileAmount) { _, v in amount = v }
    }

    private var toolbar: some View {
        HStack(spacing: 10) {
            Button { ed.togglePlay() } label: { Image(systemName: ed.playing ? "pause.fill" : "play.fill").frame(width: 16) }
                .help("Play the selection, or from it (Space)").disabled(ed.masterURL == nil)
            Text("\(timeString(ed.playhead)) / \(timeString(ed.transcript?.duration ?? 0))")
                .monospacedDigit().foregroundStyle(.secondary)
            Menu {
                ForEach(EditorModel.rates, id: \.self) { r in
                    Button { ed.rate = r } label: { if ed.rate == r { Label(rateLabel(r), systemImage: "checkmark") } else { Text(rateLabel(r)) } }
                }
            } label: { Text(rateLabel(ed.rate)).monospacedDigit() }
                .menuStyle(.borderlessButton).fixedSize()
                .help("Playback speed, pitch kept ([ slower, ] faster)")
            Divider().frame(height: 18)
            Button { ed.toggleCut() } label: { Label("Cut", systemImage: "scissors") }.disabled(ed.selected.isEmpty)
            Menu {
                ForEach(ed.fxList, id: \.0) { k, label in Button(label) { ed.setFX(k) } }
                Divider()
                Button("Remove Effect") { ed.setFX(nil) }
            } label: { Label("Effect", systemImage: "wand.and.rays") }
                .fixedSize().disabled(ed.selected.isEmpty)
            Spacer()
            Menu {
                Button { ed.setProfile(nil) } label: { if ed.profile == nil { Label("None", systemImage: "checkmark") } else { Text("None") } }
                ForEach(ed.profiles, id: \.self) { p in
                    Button { ed.setProfile(p) } label: { if ed.profile == p { Label(p, systemImage: "checkmark") } else { Text(p) } }
                }
                let rep = ed.profileReport
                if !rep.isEmpty {
                    Divider()
                    Section("Last render vs. the release") {
                        ForEach(rep, id: \.self) { Text($0) }
                    }
                }
            } label: { Label("Mic: \(ed.profile ?? "none")", systemImage: "mic") }
                .fixedSize().help("Match the EQ, loudness balance and outro of an earlier release (booth profile make …)")
            if ed.profile != nil {
                Slider(value: $amount, in: 0...1) { editing in if !editing { ed.setProfile(ed.profile, amount: amount) } }
                    .frame(width: 80).help("How much of the profile's EQ to apply: \(Int(amount * 100))%")
            }
            Divider().frame(height: 18)
            Button("Revert") { ed.revert() }.disabled(ed.pending == 0 || m.isBusy)
            Button { m.applyEdits() } label: {
                Label(ed.pending == 0 ? "Re-render" : "Apply \(ed.pending) change\(ed.pending == 1 ? "" : "s")", systemImage: "checkmark.circle")
            }
            .buttonStyle(.borderedProminent).tint(ed.pending == 0 ? .secondary : .accentColor)
            .disabled(m.isBusy || m.sessionCount == 0)
            .keyboardShortcut(.return, modifiers: .command).help("Rebuild and re-master with these edits (⌘↩)")
            Button { m.openReport() } label: { Image(systemName: "doc.richtext") }
                .help("Open the full review report in your browser").disabled(m.reviewURL == nil)
        }
    }
}

/// "1×", "1.25×"
func rateLabel(_ r: Float) -> String {
    (r == r.rounded() ? String(Int(r)) : String(format: "%g", r)) + "×"
}
