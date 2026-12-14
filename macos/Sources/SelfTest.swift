import AppKit
import AVFoundation
import Foundation

/// `Booth --selftest`: exercises everything except the live mic + window.
enum SelfTest {
    static func run() -> Bool {
        var allOK = true
        func check(_ name: String, _ cond: Bool, _ detail: String = "") {
            print((cond ? "  ok   " : "  FAIL ") + name + (detail.isEmpty ? "" : "  — " + detail))
            if !cond { allOK = false }
        }
        let paths = BoothPaths.current
        let root = paths.data
        print("data: \(root.path)\ncode: \(paths.code.path)\nbin:  \(paths.bin.path)\nmodels: \(paths.models.path)")
        if paths.scratch {
            // a throwaway library (-dataPath @tmp); test projects can come with the app copy under test
            let seed = Bundle.main.resourceURL!.appendingPathComponent("test-data/projects")
            for name in (try? FileManager.default.contentsOfDirectory(atPath: seed.path)) ?? [] {
                try? FileManager.default.copyItem(at: seed.appendingPathComponent(name),
                                                  to: paths.projects.appendingPathComponent(name))
            }
        }
        defer { if paths.scratch { try? FileManager.default.removeItem(at: root) } }

        // 0. the sandbox: the standalone app and the tools it starts can't read your files
        if BoothPaths.sandboxed {
            let home = String(cString: getpwuid(getuid()).pointee.pw_dir)
            let appSees = (try? FileManager.default.contentsOfDirectory(atPath: home)) != nil
            let (lsCode, _) = sh("/bin/ls", [home], cwd: root)
            let (pyCode, _) = sh(paths.bin.appendingPathComponent("python3").path,
                                 ["-I", "-c", "import os,sys; os.listdir(sys.argv[1])", home], cwd: root)
            check("sandbox: neither the app nor its tools can list your home folder",
                  !appSees && lsCode != 0 && pyCode != 0, "app \(appSees ? "could" : "couldn't"), ls exit \(lsCode), python exit \(pyCode)")
        } else {
            print("  (not sandboxed: \(paths.bundled ? "standalone app signed without the sandbox" : "source checkout"))")
        }

        // 1. fuzzy ratio + normalization match the Python side
        let r = fuzzRatio(Array("hello world".utf8), Array("hello wrld".utf8))
        check("fuzzRatio matches rapidfuzz (95.24)", abs(r - 95.238) < 0.01, String(format: "%.3f", r))
        check("normWord", normWord("It\u{2019}s") == "it's" && normWord("*my*") == "my" && normWord("Go\u{2026}") == "go")

        // 2. script export via the booth launcher: tests/selftest_script.md (the live checks use
        //    it, so they don't depend on your projects), and your first project if there is one
        let sdir = FileManager.default.temporaryDirectory.appendingPathComponent("booth-selftest-script-\(getpid())")
        try? FileManager.default.createDirectory(at: sdir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: sdir) }
        try? FileManager.default.copyItem(at: paths.code.appendingPathComponent("tests/selftest_script.md"),
                                          to: sdir.appendingPathComponent("script.md"))
        func export(_ p: String) -> (Int32, ScriptDoc?) {
            let (code, out) = sh(paths.launcher.path, ["export-script", p], cwd: root)
            return (code, try? JSONDecoder().decode(ScriptDoc.self, from: Data(out.utf8)))
        }
        let (code, doc) = export(sdir.path)
        check("export-script decodes (tests/selftest_script.md)", code == 0 && doc != nil,
              doc.map { "\($0.items.count) items, \($0.words.count) words" } ?? "exit \(code)")
        guard let d = doc else { return false }
        let projects = ((try? FileManager.default.contentsOfDirectory(atPath: root.appendingPathComponent("projects").path)) ?? [])
            .filter { !$0.hasPrefix("_") && !$0.hasPrefix(".") }.sorted()
        if let proj = projects.first {
            let (c, pd) = export(proj)
            check("export-script decodes (\(proj))", c == 0 && pd != nil, pd.map { "\($0.items.count) items" } ?? "exit \(c)")
        }

        // 4. capture path: 44.1 kHz stereo in -> 48 kHz mono CAF out, readable by the pipeline
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("booth-selftest-\(getpid())")
        try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let caf = tmp.appendingPathComponent("audio.caf")
        let inFmt = AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 2)!
        let rec = Recorder()
        var levels = 0
        rec.onLevel = { _, _ in levels += 1 }
        do {
            try rec.prepare(url: caf, inputFormat: inFmt)
            for chunk in 0..<20 {                         // 2 s in 100 ms chunks
                let buf = AVAudioPCMBuffer(pcmFormat: inFmt, frameCapacity: 4410)!
                buf.frameLength = 4410
                for c in 0..<2 {
                    let p = buf.floatChannelData![c]
                    for i in 0..<4410 { p[i] = 0.3 * sinf(2 * .pi * 440 * Float(chunk * 4410 + i) / 44100) }
                }
                rec.process(buf)
            }
            let recent = rec.recentWAV()
            rec.finish()
            check("resampler tail drained", abs(rec.elapsed - 2.0) < 0.002, String(format: "%.4f s", rec.elapsed))
            let f = try AVAudioFile(forReading: caf)
            let frames = f.length
            check("CAF is 48 kHz mono", f.fileFormat.sampleRate == 48000 && f.fileFormat.channelCount == 1)
            check("2.0 s captured (±1%)", abs(Double(frames) - 96000) < 960, "\(frames) frames")
            check("live 16 kHz buffer + window time", (recent?.wav.count ?? 0) > 32000 && abs(recent?.start ?? -1) < 0.001,
                  "\(recent?.wav.count ?? 0) bytes from t=\(String(format: "%.3f", recent?.start ?? -1))")
            check("live envelope", abs(rec.envelope.duration - 2.0) < 0.02 && abs(rec.envelope.peak - 0.3) < 0.01,
                  String(format: "%.2f s, peak %.3f", rec.envelope.duration, rec.envelope.peak))
            let fe = Envelope.load(url: caf)
            check("file envelope (CAF)", fe.map { abs($0.duration - 2.0) < 0.02 && abs($0.peak - 0.3) < 0.01 } ?? false,
                  fe.map { String(format: "%.2f s, peak %.3f", $0.duration, $0.peak) } ?? "unreadable")
            let flac = tmp.appendingPathComponent("audio.flac")
            sh(BoothPaths.current.bin.appendingPathComponent("ffmpeg").path, ["-loglevel", "error", "-y", "-i", caf.path, flac.path], cwd: tmp)
            let ff = Envelope.load(url: flac)
            check("file envelope (FLAC, terminal booth)", ff.map { abs($0.duration - 2.0) < 0.02 && abs($0.peak - 0.3) < 0.01 } ?? false,
                  ff.map { String(format: "%.2f s, peak %.3f", $0.duration, $0.peak) } ?? "unreadable")
            check("level callback", levels == 20, "\(levels)")
            let py = paths.bin.appendingPathComponent("python3").path
            let (pc, po) = sh(py, ["-I", "-c", "import soundfile as sf,sys; x,sr=sf.read(sys.argv[1]); print(sr, len(x)/sr, abs(x).max())", caf.path], cwd: tmp)
            let parts = po.split(separator: " ").compactMap { Double($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
            let readOK = pc == 0 && parts.count == 3 && parts[0] == 48000 && abs(parts[1] - 2.0) < 0.01
            check("pipeline (soundfile) reads the CAF", readOK, po.trimmingCharacters(in: .whitespacesAndNewlines))
        } catch {
            check("capture path", false, error.localizedDescription)
        }

        // 5. live follow round-trip through a local whisper-server
        let aiff = tmp.appendingPathComponent("s.aiff"), wav16 = tmp.appendingPathComponent("s.wav")
        _ = sh("/usr/bin/say", ["-o", aiff.path, "Sorry, I didn't mean to wake you up this late."], cwd: tmp)
        _ = sh(BoothPaths.current.bin.appendingPathComponent("ffmpeg").path,
               ["-loglevel", "error", "-y", "-i", aiff.path, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav16.path], cwd: tmp)
        let ws = WhisperServer()
        var heard = ""
        var heardWords: [ASRWord] = []
        do {
            try ws.start()
            let audio = (try? Data(contentsOf: wav16)) ?? Data()
            let sem = DispatchSemaphore(value: 0)
            Task.detached {
                for _ in 0..<240 {                    // wait for the model to load (a cold start on a CI VM can take 30 s)
                    if let r = await ws.transcribe(wav: audio, offset: 10), !r.text.isEmpty { heard = r.text; heardWords = r.words; break }
                    try? await Task.sleep(nanoseconds: 250_000_000)
                }
                sem.signal()
            }
            sem.wait()
            liveE2E(root: root, ws: ws, d: d, tmp: tmp, check)
            ws.stop()
        } catch {
            check("whisper-server starts", false, error.localizedDescription)
        }
        check("whisper-server transcribes", heard.lowercased().contains("wake"), heard.trimmingCharacters(in: .whitespaces))
        let ordered = zip(heardWords, heardWords.dropFirst()).allSatisfy { $0.t0 <= $1.t0 }
        let wake = heardWords.first { $0.w == "wake" }
        check("word timestamps (offset, merged, ordered)",
              heardWords.count >= 6 && ordered && heardWords.allSatisfy { $0.t0 >= 10 && !$0.raw.hasPrefix("'") }
                && wake.map { $0.t1 > $0.t0 && $0.t0 < 12 } == true,
              heardWords.prefix(8).map { "\($0.w)@\(String(format: "%.2f", $0.t0))" }.joined(separator: " "))
        let la = LiveAligner(doc: d)
        la.beginSession("t")
        la.ingest(heardWords, windowStart: 9)
        let late = d.words.firstIndex { normWord($0) == "late" } ?? 99
        check("live words move the cursor", la.pos >= late - 2, "pos \(la.pos) (line ends at \(late))")

        // 6. live alignment over simulated recognition windows: one take per line, retake split
        alignSim(d, check)

        // 7. review editor model on the synthetic project (tests/edits_test.py builds it)
        MainActor.assumeIsolated { editorTest(root: root, check) }

        // 8. File menu: where projects live (Save As inside projects/ keeps a name; elsewhere a path)
        MainActor.assumeIsolated {
            let m = AppModel()
            let inside = root.appendingPathComponent("projects/some-copy")
            let outside = URL(fileURLWithPath: "/Volumes/Backup/booth/some-copy")
            check("project ids: a name inside projects/, a path elsewhere",
                  m.id(for: inside) == "some-copy" && m.id(for: outside) == outside.path
                    && m.dir(of: "some-copy").standardizedFileURL == inside.standardizedFileURL
                    && m.dir(of: outside.path) == outside
                    && m.displayName(outside.path) == "some-copy — booth", "")
        }

        // 9. Publish: the draft `booth publish` prints decodes; nothing links to Reddit before an upload
        if FileManager.default.fileExists(atPath: root.appendingPathComponent("projects/_synth").path) {
            let (code, out) = sh(paths.launcher.path, ["publish", "_synth", "--json"], cwd: root)
            let d = try? JSONDecoder().decode(PublishDraft.self, from: Data(out.utf8))
            check("publish draft decodes (booth publish --json)",
                  code == 0 && d.map { !$0.rendered.title.isEmpty && ($0.soundgasm_url != nil || $0.reddit_urls.isEmpty) } == true,
                  d?.rendered.title ?? String(out.suffix(200)))
        }

        print(allOK ? "SELFTEST PASS" : "SELFTEST FAIL")
        return allOK
    }

    enum Step { case read(Int), partial(Int, Int), pause(Double), mark }

    /// Speak `steps` at 0.32 s/word, feed 8 s windows every 1.2 s with ±0.12 s timing jitter (and,
    /// with noise, misheard/dropped words) like the live loop, then compare each line's takes with
    /// what was read: one take per reading, the last one timed to ±0.4 s.
    @MainActor
    static func editorTest(root: URL, _ check: (String, Bool, String) -> Void) {
        let proj = root.appendingPathComponent("projects/_synth")
        let editsURL = proj.appendingPathComponent("edits.json")
        guard FileManager.default.fileExists(atPath: proj.appendingPathComponent("build/transcript.json").path) else {
            check("editor (needs projects/_synth: run tests/edits_test.py)", false, ""); return
        }
        let saved = try? Data(contentsOf: editsURL)
        defer { if let saved { try? saved.write(to: editsURL) } else { try? FileManager.default.removeItem(at: editsURL) } }
        try? Data(#"{"version":1,"ops":[]}"#.utf8).write(to: editsURL)
        let ed = EditorModel(root: root)
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 800, height: 600), styleMask: [.titled], backing: .buffered, defer: true)
        let tv = TranscriptTextView(usingTextLayoutManager: false)
        win.contentView = tv
        ed.textView = tv
        ed.load(projectDir: proj)
        // each action is its own undo step, as when they come from separate clicks
        func refresh() { tv.textStorage?.setAttributedString(ed.buildText()); RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
        refresh()
        let w = ed.words
        func idx(_ seq: [String]) -> [Int] {
            let n = w.map { $0.text.lowercased().trimmingCharacters(in: .punctuationCharacters) }
            for i in 0...(n.count - seq.count) where Array(n[i..<i + seq.count]) == seq { return Array(i..<i + seq.count) }
            return []
        }
        let al = idx(["absolutely", "lovely"]), ko = idx(["kind", "of"]), the = idx(["lovely", "the"]).last
        guard al.count == 2, ko.count == 2, let the else { check("editor finds words", false, "\(al) \(ko)"); return }
        check("editor loads the transcript", ed.transcript != nil && !w.isEmpty && ed.fxList.count >= 10, "\(w.count) words")
        ed.select(al); ed.toggleCut(); refresh()
        ed.select(ko); ed.toggleCut(); refresh()
        let cuts = ed.ops.filter { $0.op == "cut" }
        check("cut: two separate runs, the word between kept",
              cuts.count == 2 && (al + ko).allSatisfy { ed.isCut(w[$0]) } && !ed.isCut(w[the]),
              cuts.map { "\($0.t0!)-\($0.t1!)" }.joined(separator: " "))
        let neighbours = w.filter { $0.sid == w[al[0]].sid && !(al + ko).contains(w.firstIndex(of: $0)!) }
        // no neighbour is cut, and none loses more than the recognizer's own word overlap (+30 ms)
        let cutWords = (al + ko).map { w[$0] }
        func ov(_ a0: Double, _ a1: Double, _ b0: Double, _ b1: Double) -> Double { max(0, min(a1, b1) - max(a0, b0)) }
        check("cut ranges don't touch neighbouring words",
              cuts.allSatisfy { c in neighbours.allSatisfy { n in
                  !c.covers(n) && ov(n.s0, n.s1, c.t0!, c.t1!) <= 0.03 + (cutWords.map { ov(n.s0, n.s1, $0.s0, $0.s1) }.max() ?? 0) } },
              cuts.map { "\($0.t0!)-\($0.t1!)" }.joined(separator: " "))
        let saved1 = (try? Data(contentsOf: editsURL)).flatMap { try? JSONDecoder().decode(EditsFile.self, from: $0) }
        check("edits saved to edits.json", saved1?.ops == ed.ops, "")
        win.undoManager?.undo(); refresh()
        check("undo restores the previous edit", !ed.isCut(w[ko[0]]) && ed.isCut(w[al[0]]), "")
        win.undoManager?.redo(); refresh()
        check("redo", ed.isCut(w[ko[0]]), "")
        ed.select(al + [the] + ko); ed.toggleCut(); refresh()
        check("cut across a kept word cuts it too, one range", ed.ops.filter { $0.op == "cut" }.count == 1 && ed.isCut(w[the]), "")
        ed.select(al + [the] + ko); ed.toggleCut(); refresh()
        check("restore", ed.ops.filter { $0.op == "cut" }.isEmpty, "")
        ed.select(al); ed.setFX("phone"); ed.select([al[1], the]); ed.setFX("echo"); refresh()
        check("effects: later one wins on overlap",
              ed.fxOf(w[al[0]]) == "phone" && ed.fxOf(w[al[1]]) == "echo" && ed.fxOf(w[the]) == "echo"
                && ed.ops.filter { $0.op == "fx" }.count == 2, ed.ops.map { $0.fx ?? "" }.joined(separator: ","))
        ed.select([al[1]]); ed.setFX(nil); refresh()
        check("remove effect from one word", ed.fxOf(w[al[1]]) == nil && ed.fxOf(w[the]) == "echo" && ed.fxOf(w[al[0]]) == "phone", "")
        ed.select(al); ed.setText("simply gorgeous"); refresh()
        let s = tv.string
        check("text correction replaces the words in view", s.contains("simply gorgeous") && !s.lowercased().contains("absolutely"), "")
        ed.select(al); check("selecting the corrected text selects its words", ed.selected == al, "\(ed.selected)")
        ed.setText(""); refresh()
        check("undo text correction", tv.string.lowercased().contains("absolutely lovely"), "")
        ed.select(ko); ed.setOutro(here: true)
        check("outro anchored to a word", ed.outroOp?.sid == w[ko[0]].sid && ed.outroOp?.t == w[ko[0]].s0, "")
        ed.setOutro(at: "off"); check("outro off", ed.outroOp?.at == "off", "")
        let menu = ed.contextMenu()
        check("context menu has cut, effects and outro",
              menu.items.contains { $0.title.hasPrefix("Cut") } && menu.items.contains { $0.title == "Effect" && ($0.submenu?.items.count ?? 0) >= 10 }
                && menu.items.contains { $0.title.hasPrefix("Outro") }, menu.items.map(\.title).joined(separator: " | "))
    }

    static func runSim(_ d: ScriptDoc, _ steps: [Step], noise: Bool, seed: UInt64 = 42, clickFirst: Bool = true,
                       unchecked: Set<Int> = []) -> (problems: [String], saved: SavedAlign, takes: [Int: [Take]]) {
        let byId = Dictionary(uniqueKeysWithValues: d.items.map { ($0.id, $0) })
        var tl: [ASRWord] = [], marks: [Double] = []
        var t = 3.0, spoken = 0
        var readings: [Int: Int] = [:], lastSpan: [Int: (Double, Double)] = [:]
        func speak(_ id: Int, _ n: Int?) {
            let it = byId[id]!, w0 = it.w0!, w1 = n.map { it.w0! + $0 } ?? it.w1!
            var heard: [Double] = []
            for j in w0..<w1 {
                spoken += 1
                if !(noise && spoken % 11 == 0) {
                    let w = noise && spoken % 7 == 0 ? "qxv" : d.words[j]     // misheard (not a script word)
                    tl.append(ASRWord(raw: w, w: w, t0: t, t1: t + 0.26))
                    if w != "qxv" { heard.append(t) }
                }
                t += 0.32
            }
            readings[id, default: 0] += 1
            if n == nil, let f = heard.first, let l = heard.last { lastSpan[id] = (f, l + 0.26) }
            t += 0.5
        }
        for st in steps {
            switch st {
            case .read(let id): speak(id, nil); t += 0.8
            case .partial(let id, let n): speak(id, n)
            case .pause(let p): t += p
            case .mark: marks.append(t); t += 0.6
            }
        }
        let al = LiveAligner(doc: d)
        al.beginSession("sim")
        let firstLine = steps.compactMap { st -> Int? in
            switch st { case .read(let i), .partial(let i, _): return i; default: return nil }
        }.first
        if clickFirst, let f = firstLine { al.pos = byId[f]!.w0! }     // the reader clicked the line they start on
        var rng: UInt64 = seed
        func jitter() -> Double {
            rng = rng &* 6364136223846793005 &+ 1442695040888963407
            return (Double(rng >> 33) / Double(UInt64(1) << 31) - 0.5) * 0.24
        }
        var now = 4.0 + Double(seed % 5) * 0.23        // windows land at different phases per seed
        var pending = marks
        while now < t + 3 {
            while let m = pending.first, m < now { al.mark(m); pending.removeFirst() }
            let ws = now - 8
            let win = tl.filter { $0.t0 >= ws && $0.t1 <= now }.map { w -> ASRWord in
                var w = w; let j = jitter(); w.t0 += j; w.t1 += j; return w
            }
            al.ingest(win, windowStart: ws)
            now += 1.2
        }
        var bad: [String] = []
        for (id, n) in readings.sorted(by: { $0.key < $1.key }) where !unchecked.contains(id) {
            let ts = al.takes[id] ?? []
            let fmt = ts.map { String(format: "%.2f-%.2f", $0.t0, $0.t1) }
            if ts.count != n { bad.append("line \(id): \(ts.count) takes \(fmt), read \(n)×"); continue }
            if let (a, b) = lastSpan[id], let l = ts.last, abs(l.t0 - a) > 0.4 || abs(l.t1 - b) > 0.45 {
                bad.append("line \(id): last take \(fmt.last!) vs \(String(format: "%.2f-%.2f", a, b))")
            }
        }
        return (bad, al.saved(session: "sim"), al.takes)
    }

    static func alignSim(_ d: ScriptDoc, _ check: (String, Bool, String) -> Void) {
        let says = d.items.filter { $0.kind == "say" && ($0.w1 ?? 0) > ($0.w0 ?? 0) }.map(\.id)
        guard says.count >= 6, let retake = d.items.first(where: { $0.kind == "say" && ($0.w1! - $0.w0!) >= 6 }) else {
            check("alignment sim needs 6 lines", false, ""); return
        }
        // A: flub a line after four words, retake marker, read it again; the rest straight through
        var a: [Step] = []
        for id in says.prefix(6) {
            if id == retake.id { a += [.partial(id, 4), .mark] }
            a.append(.read(id))
        }
        let seeds: [UInt64] = [42, 7, 99, 1234, 5]
        func sweep(_ name: String, _ steps: [Step], noise: Bool, clickFirst: Bool = true,
                   unchecked: Set<Int> = []) -> (problems: [String], saved: SavedAlign, takes: [Int: [Take]]) {
            var probs: [String] = []
            var first: (problems: [String], saved: SavedAlign, takes: [Int: [Take]])?
            for sd in seeds {
                let r = runSim(d, steps, noise: noise, seed: sd, clickFirst: clickFirst, unchecked: unchecked)
                probs += r.problems.map { "seed \(sd) \($0)" }
                if first == nil { first = r }
            }
            check(name + " (\(seeds.count) seeds)", probs.isEmpty, probs.prefix(3).joined(separator: "; "))
            return first!
        }
        _ = sweep("live alignment: flub + retake → 2 takes, others 1, times ±0.4 s", a, noise: false)
        // B: read three lines, mark, jump back two lines and carry on; with recognition errors
        let b: [Step] = [.read(says[1]), .read(says[2]), .read(says[3]), .mark,
                         .read(says[2]), .read(says[3]), .read(says[4]), .read(says[5])]
        let rb = sweep("live alignment: jump back two lines, misheard words", b, noise: true)
        // C: later in the script, long lines; one line read three times (two retakes), one flubbed
        // mid-way then picked up from its start, with recognition errors
        let late = Array(says.dropFirst(20).prefix(8))
        let longest = late.max { (byWord($0, d)) < (byWord($1, d)) }!
        var c: [Step] = []
        for (k, id) in late.enumerated() {
            if k == 2 { c += [.read(id), .mark, .read(id), .mark] }
            if id == longest { c += [.partial(id, byWord(id, d) / 2), .mark] }
            c.append(.read(id))
        }
        _ = sweep("live alignment: long lines, double retake, mid-line flub", c, noise: true)
        // D: start reading 40 lines in without clicking there; it should find the place by itself
        // (the first line may be partly missed while it searches)
        let far = Array(says.dropFirst(40).prefix(5))
        _ = sweep("live alignment: finds the place when reading starts elsewhere", far.map { Step.read($0) }, noise: true,
                  clickFirst: false, unchecked: [far[0]])
        let re = LiveAligner(doc: d)
        re.load(session: "sim", saved: rb.saved)
        check("live_align.json round-trip", re.takes.mapValues { $0.count } == rb.takes.mapValues { $0.count }, "")

        // edges snap to the voiced audio: room tone, then speech 5.0–7.0 s with a 100 ms breath at 6.0
        let env = Envelope(sampleRate: 48000)
        env.append(bins: (0..<1000).map { i -> Float in
            let t = Double(i) / 100
            if t >= 5.0 && t < 7.0 && !(t >= 6.0 && t < 6.1) { return 0.2 }
            return 0.002
        })
        let (s0, s1) = env.snap(5.6, 6.5)
        check("take edges snap to the voice", abs(s0 - 4.97) < 0.02 && abs(s1 - 7.04) < 0.02,
              String(format: "%.2f–%.2f", s0, s1))
    }

    /// The real live path: four lines spoken by `say` (one restarted mid-way with no clap or Space),
    /// streamed through whisper-server as 8 s windows every 1.2 s, aligned as while recording.
    static func liveE2E(root: URL, ws: WhisperServer, d: ScriptDoc, tmp: URL, _ check: (String, Bool, String) -> Void) {
        let says = d.items.filter { $0.kind == "say" && ($0.w1 ?? 0) > ($0.w0 ?? 0) }
        guard says.count > 5 else { return }
        let L = Array(says[1...4])
        func synth(_ text: String) -> [Int16] {
            let aiff = tmp.appendingPathComponent("e2e.aiff"), raw = tmp.appendingPathComponent("e2e.raw")
            sh("/usr/bin/say", ["-o", aiff.path, text], cwd: tmp)
            sh(BoothPaths.current.bin.appendingPathComponent("ffmpeg").path,
               ["-loglevel", "error", "-y", "-i", aiff.path, "-ar", "16000", "-ac", "1", "-f", "s16le", raw.path], cwd: tmp)
            let data = (try? Data(contentsOf: raw)) ?? Data()
            return data.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
        }
        var pcm = [Int16](repeating: 0, count: 16000 * 3)          // room tone
        var truth: [Int: (Double, Double)] = [:], reads: [Int: Int] = [:]
        func speak(_ text: String, _ id: Int, full: Bool, pause: Double) {
            let x = synth(text), base = Double(pcm.count) / 16000
            let voiced = x.indices.filter { abs(Int($0 == 0 ? 0 : x[$0])) > 300 }
            pcm += x
            reads[id, default: 0] += 1
            if full, let a = voiced.first, let b = voiced.last { truth[id] = (base + Double(a) / 16000, base + Double(b) / 16000) }
            pcm += [Int16](repeating: 0, count: Int(pause * 16000))
        }
        let clean = { (it: ScriptItem) in (it.text ?? "").replacingOccurrences(of: "*", with: "") }
        speak(clean(L[0]), L[0].id, full: true, pause: 1.2)
        speak(clean(L[1]), L[1].id, full: true, pause: 1.2)
        speak(clean(L[2]).split(separator: " ").prefix(4).joined(separator: " "), L[2].id, full: false, pause: 0.9)
        speak(clean(L[2]), L[2].id, full: true, pause: 1.2)
        speak(clean(L[3]), L[3].id, full: true, pause: 2.0)

        let al = LiveAligner(doc: d)
        al.beginSession("e2e")
        al.pos = L[0].w0!
        let end = Double(pcm.count) / 16000
        var now = 4.0, passes = 0
        let t0 = Date()
        while now < end + 1.2 {
            let n = min(now, end)
            let a = max(0, Int((n - 8) * 16000)), b = min(pcm.count, Int(n * 16000))
            let wav = wavData(Array(pcm[a..<b]), rate: 16000), off = Double(a) / 16000
            let sem = DispatchSemaphore(value: 0)
            nonisolated(unsafe) var got: WhisperServer.Result?
            Task.detached { got = await ws.transcribe(wav: wav, offset: off); sem.signal() }
            sem.wait()
            if let r = got { al.ingest(r.words, windowStart: off) }
            if ProcessInfo.processInfo.environment["BOOTH_DEBUG"] != nil, let r = got {
                print(String(format: "now %.1f pos %d |", n, al.pos), r.words.map { "\($0.w)@" + String(format: "%.2f", $0.t0) }.joined(separator: " "))
            }
            passes += 1
            now += 1.2
        }
        var bad: [String] = []
        for it in L {
            let ts = al.takes[it.id] ?? [], want = reads[it.id] ?? 0
            let fmt = ts.map { String(format: "%.2f-%.2f", $0.t0, $0.t1) }
            guard let (a, b) = truth[it.id], let l = ts.last, ts.count == want,
                  abs(l.t0 - a) < 0.7, abs(l.t1 - b) < 0.9 else {
                bad.append("line \(it.id): \(fmt) want \(want)× ending \(truth[it.id].map { String(format: "%.2f-%.2f", $0.0, $0.1) } ?? "?")")
                continue
            }
        }
        check("live path end-to-end (say → whisper windows → takes, unclapped restart)", bad.isEmpty,
              bad.isEmpty ? String(format: "%d passes, %.0f ms each", passes, Date().timeIntervalSince(t0) * 1000 / Double(passes))
                          : bad.joined(separator: "; "))
    }

    static func byWord(_ id: Int, _ d: ScriptDoc) -> Int {
        let it = d.items.first { $0.id == id }!
        return (it.w1 ?? 0) - (it.w0 ?? 0)
    }

    @discardableResult
    static func sh(_ exe: String, _ args: [String], cwd: URL) -> (Int32, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.currentDirectoryURL = cwd
        var env = ProcessInfo.processInfo.environment
        for (k, v) in BoothPaths.current.env { env[k] = v }
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return (-1, "") }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return (p.terminationStatus, String(data: data, encoding: .utf8) ?? "")
    }
}
