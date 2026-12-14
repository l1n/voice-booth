import AppKit
import SwiftUI

/// `Booth --snapshot out.png`: render the recording UI offscreen (no window) for a visual check.
enum Snapshot {
    @MainActor
    static func run(path: String) -> Bool {
        _ = NSApplication.shared
        let m = AppModel()
        let deadline = Date().addingTimeInterval(20)
        while m.doc == nil && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
        guard let d = m.doc else { print("script didn't load"); return false }
        // a mid-recording state a few lines into the script: room tone, four lines read (the fourth
        // flubbed once, then read again), the fifth being read right now
        let says = d.items.filter { $0.kind == "say" && ($0.w1 ?? 0) > ($0.w0 ?? 0) }
        let target = says.dropFirst(4).first
        m.setCursor((target?.w0 ?? 0) + 3)
        var bins: [Float] = []
        var rng: UInt64 = 9
        func rnd() -> Float { rng = rng &* 6364136223846793005 &+ 1442695040888963407; return Float(rng >> 40) / Float(1 << 24) }
        func silence(_ s: Double) { for _ in 0..<Int(s * 100) { bins.append(0.0012 + 0.0008 * rnd()) } }
        func speech(_ s: Double) -> (Double, Double) {
            let a = Double(bins.count) / 100
            var amp: Float = 0.2
            for i in 0..<Int(s * 100) {
                if i % 23 == 0 { amp = 0.08 + 0.3 * rnd() }                 // a new syllable
                let ph = Float(i % 23) / 23
                bins.append(max(0.002, amp * sinf(.pi * ph) * (0.75 + 0.25 * rnd())))
            }
            return (a, Double(bins.count) / 100)
        }
        var takes: [Int: [Take]] = [:]
        silence(3)
        for (k, it) in says.prefix(5).enumerated() {
            let n = Double(it.w1! - it.w0!)
            if k == 3 { let (a, b) = speech(1.4); takes[it.id] = [Take(session: "snap", t0: a, t1: b)]; silence(1.0) }
            if k == 4 { let (a, b) = speech(n * 0.33 * 0.45); takes[it.id] = [Take(session: "snap", t0: a, t1: b - 0.6)]; break }
            let (a, b) = speech(n * 0.33)
            takes[it.id, default: []].append(Take(session: "snap", t0: a, t1: b))
            silence(1.5)
        }
        let env = Envelope(sampleRate: 48000)
        env.append(bins: bins)
        m.envelopes["snap"] = env
        m.liveSession = "snap"
        m.takes = takes
        m.phase = .recording
        m.elapsed = Double(bins.count) / 100
        m.markers = [21.4]
        m.rmsDB = -24
        m.peakDB = -9
        m.sessionCount = 1
        let at = min(d.words.count, (target?.w0 ?? 0) + 3)
        m.heard = d.words[max(0, at - 9)..<at].joined(separator: " ")
        let cur = d.items.firstIndex { $0.id == m.currentItem } ?? 0
        let slice = Array(d.items[max(0, cur - 5)..<min(d.items.count, cur + 6)])
        let view = VStack(spacing: 0) {
            TopBar().fixedSize(horizontal: false, vertical: true)
            Divider()
            VStack(alignment: .leading, spacing: m.fontSize * 0.45) {
                ForEach(slice) { ItemRow(item: $0) }
            }
            .padding(.horizontal, 36).padding(.vertical, 20)
            .frame(maxWidth: 940, alignment: .leading)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .clipped()
            Divider()
            StatusBar().fixedSize(horizontal: false, vertical: true)
        }
        .environmentObject(m)
        .frame(width: 1280, height: 860)
        .background(Color(nsColor: .windowBackgroundColor))
        let host = NSHostingView(rootView: view)
        let win = window(host, width: 1280, height: 860)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        host.layoutSubtreeIfNeeded()
        defer { win.close() }
        return capture(host, path)
    }

    /// An offscreen window in the light appearance (so screenshots look the same whatever the
    /// system's setting, and native controls draw properly).
    @MainActor
    static func window(_ host: NSView, width: CGFloat, height: CGFloat) -> NSWindow {
        NSApp.appearance = NSAppearance(named: .aqua)
        let win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: height), styleMask: [.titled, .resizable],
                           backing: .buffered, defer: false)
        win.appearance = NSAppearance(named: .aqua)
        win.isOpaque = true
        win.backgroundColor = .windowBackgroundColor
        win.contentView = host
        win.layoutIfNeeded()
        return win
    }

    /// `Booth --snapshot-editor out.png [project]`: the review editor in an offscreen window,
    /// with a few edits made, for a visual check.
    @MainActor
    static func runEditor(path: String, project: String?) -> Bool {
        _ = NSApplication.shared
        let m = AppModel()
        if let project { m.project = project }
        let deadline = Date().addingTimeInterval(20)
        while (m.doc == nil || m.editor.transcript == nil) && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
        guard m.editor.transcript != nil else { print("no transcript"); return false }
        m.pane = .review
        let host = NSHostingView(rootView: ContentView().environmentObject(m))
        let win = window(host, width: 1280, height: 820)
        defer { win.close() }
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        let ed = m.editor
        let w = ed.words
        if w.count > 60 {   // show the edit styles without saving anything
            let keep = ed.ops
            let hadFile = ed.projectDir.map { FileManager.default.fileExists(atPath: $0.appendingPathComponent("edits.json").path) } ?? false
            ed.select(Array(14...16)); ed.toggleCut()
            ed.select(Array(30...35)); ed.setFX("echo")
            ed.select(Array(44...45)); ed.setText("corrected words")
            RunLoop.main.run(until: Date().addingTimeInterval(0.3))
            ed.select(Array(52...54))
            RunLoop.main.run(until: Date().addingTimeInterval(0.5))
            host.layoutSubtreeIfNeeded()
            let ok = capture(host, path)
            if let p = ed.projectDir {   // put the edits back exactly
                let u = p.appendingPathComponent("edits.json")
                if hadFile {
                    let enc = JSONEncoder(); enc.outputFormatting = [.prettyPrinted, .sortedKeys]
                    try? enc.encode(EditsFile(ops: keep)).write(to: u)
                } else { try? FileManager.default.removeItem(at: u) }
            }
            return ok
        }
        return capture(host, path)
    }

    /// `Booth --snapshot-publish out.png project`: the Publish sheet, for a visual check.
    @MainActor
    static func runPublish(path: String, project: String) -> Bool {
        _ = NSApplication.shared
        let m = AppModel()
        m.project = project
        Task { @MainActor in _ = await m.loadPublishDraft(project) }
        let deadline = Date().addingTimeInterval(20)
        while m.publishDraft == nil && m.alert == nil && Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
        guard m.publishDraft != nil else { print("no draft: \(m.alert ?? "timed out")"); return false }
        let host = NSHostingView(rootView: PublishSheet().environmentObject(m))
        let win = window(host, width: 700, height: 780)
        defer { win.close() }
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        host.layoutSubtreeIfNeeded()
        return capture(host, path)
    }

    @MainActor
    static func capture(_ v: NSView, _ path: String) -> Bool {
        guard let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return false }
        v.cacheDisplay(in: v.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        do { try png.write(to: URL(fileURLWithPath: path)) } catch { print(error); return false }
        print("wrote \(path)")
        return true
    }
}
