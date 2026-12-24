import SwiftUI

struct ContentView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        VStack(spacing: 0) {
            TopBar()
            Divider()
            Group {
                switch m.pane {
                case .script: TeleprompterView()
                case .review: EditorView(ed: m.editor)
                case .log: LogView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            StatusBar()
        }
    }
}

func timeString(_ t: Double) -> String { String(format: "%d:%02d", Int(t) / 60, Int(t) % 60) }

struct TopBar: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        HStack(spacing: 12) {
            Picker("", selection: $m.project) {
                ForEach(m.projects, id: \.self) { Text(m.displayName($0)).tag(Optional($0)) }
            }
            .labelsHidden().frame(width: 190).disabled(m.isBusy)
            Button { m.showImport = true } label: { Image(systemName: "square.and.arrow.down") }
                .help("Import a script (scriptbin or AO3 link, or a file)").disabled(m.isBusy)
            Picker("", selection: $m.pane) {
                ForEach(Pane.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented).labelsHidden().frame(width: 210)
            Spacer()
            statusLabel
            LevelMeter(rms: m.rmsDB, peak: m.peakDB)
            Circle().fill(m.clapFlash ? Color.orange : Color.secondary.opacity(0.15))
                .frame(width: 12, height: 12).help("Flashes on a clap or retake marker")
            Button { m.markRetake() } label: { Label("Retake", systemImage: "arrow.uturn.backward") }
                .keyboardShortcut(.space, modifiers: []).disabled(m.phase != .recording)
                .help("Mark a retake (Space) — or just clap")
            Button { m.toggleRecord() } label: {
                Label(m.isRecording ? "Stop" : "Record", systemImage: m.isRecording ? "stop.fill" : "record.circle")
            }
            .buttonStyle(.borderedProminent).tint(m.isRecording ? .red : .accentColor)
            .keyboardShortcut("r", modifiers: .command)
            .disabled(m.phase == .processing || m.doc == nil)
            Button { m.buildAndMaster() } label: { Label("Build & Master", systemImage: "wand.and.stars") }
                .keyboardShortcut("b", modifiers: .command).disabled(m.isBusy || m.sessionCount == 0)
                .help("Resolve takes, mix SFX, master (⌘B)")
            Button { m.exportMaster() } label: { Label("Export…", systemImage: "square.and.arrow.up") }
                .disabled(m.isBusy || !m.hasMix)
                .help("Save the master as MP3, M4A, WAV or FLAC (⇧⌘E)")
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .sheet(isPresented: $m.showImport) { ImportSheet() }
        .sheet(isPresented: $m.showPublish) { PublishSheet() }
    }

    @ViewBuilder var statusLabel: some View {
        switch m.phase {
        case .idle:
            Text("\(m.sessionCount) session\(m.sessionCount == 1 ? "" : "s") recorded").foregroundStyle(.secondary)
        case .roomTone(let n):
            Text("Room tone — stay quiet… \(n)").foregroundStyle(.orange).monospacedDigit()
        case .recording:
            Text("● REC \(timeString(m.elapsed))  ·  \(m.markers.count) retake\(m.markers.count == 1 ? "" : "s")")
                .foregroundStyle(.red).monospacedDigit()
        case .processing:
            if let j = m.job {
                HStack(spacing: 8) {
                    ProgressView(value: j.frac).progressViewStyle(.linear).frame(width: 110)
                    Text(j.stage.isEmpty ? j.title : j.stage).lineLimit(1)
                }
                .onTapGesture { m.pane = .log }
            } else {
                HStack(spacing: 6) { ProgressView().controlSize(.small); Text("Working…") }
            }
        }
    }
}

struct LevelMeter: View {
    let rms: Float
    let peak: Float
    var body: some View {
        GeometryReader { g in
            let w = g.size.width
            let fr = CGFloat(max(0, min(1, (rms + 60) / 60)))
            let fp = CGFloat(max(0, min(1, (peak + 60) / 60)))
            ZStack(alignment: .leading) {
                RoundedRectangle(cornerRadius: 3).fill(Color.secondary.opacity(0.2))
                RoundedRectangle(cornerRadius: 3)
                    .fill(peak > -1 ? Color.red : (peak > -6 ? Color.yellow : Color.green))
                    .frame(width: w * fr)
                Rectangle().fill(Color.primary.opacity(0.7)).frame(width: 2).offset(x: max(0, w * fp - 2))
            }
        }
        .frame(width: 150, height: 10)
        .help("Input level: bar = loudness, tick = peak. Aim for peaks around -12 to -6 dB; red means clipping risk.")
    }
}

/// Render a spoken line from the script's raw text, so tones, *emphasis* and mid-line
/// cues appear exactly where the author put them.
func sayText(_ it: ScriptItem, size: Double) -> AttributedString {
    let raw = (it.raw ?? it.text ?? "")
        .replacingOccurrences(of: "\u{2026}", with: "…")
    var out = AttributedString()
    func add(_ s: String, font: Font, color: Color? = nil) {
        var a = AttributedString(s)
        a.font = font
        if let c = color { a.foregroundColor = c }
        out += a
    }
    let pattern = try! NSRegularExpression(pattern: it.prose == true ? #"\[[^\]]*\bSFX\s*:[^\]]*\]|\*[^*]+\*"#
                                           : #"\[[^\]]*\]|\([^)]*\)|\*[^*]+\*"#)
    let ns = raw as NSString
    var last = 0
    for m in pattern.matches(in: raw, range: NSRange(location: 0, length: ns.length)) {
        if m.range.location > last {
            add(ns.substring(with: NSRange(location: last, length: m.range.location - last)), font: .system(size: size))
        }
        let tok = ns.substring(with: m.range)
        let inner = String(tok.dropFirst().dropLast()).trimmingCharacters(in: .whitespaces)
        switch tok.first {
        case "[":
            if inner.allSatisfy({ $0 == "." || $0 == "…" || $0 == " " }) {
                add("[listener]", font: .system(size: size * 0.72).italic(), color: .purple.opacity(0.7))
            } else if inner.range(of: "SFX", options: .caseInsensitive) != nil {
                add("♪ " + inner.replacingOccurrences(of: "SFX:", with: "").trimmingCharacters(in: .whitespaces),
                    font: .system(size: size * 0.74), color: .orange)
            } else {
                add("[" + inner + "]", font: .system(size: size * 0.74).italic(), color: .purple)
            }
        case "(":
            add("(" + inner + ")", font: .system(size: size * 0.8).italic(), color: .blue.opacity(0.85))
        default:   // *emphasis*
            add(inner, font: .system(size: size).italic().weight(.semibold))
        }
        last = m.range.location + m.range.length
    }
    if last < ns.length { add(ns.substring(from: last), font: .system(size: size)) }
    return out
}

struct ItemRow: View {
    @EnvironmentObject var m: AppModel
    let item: ScriptItem
    var body: some View {
        switch item.kind {
        case "say":
            let current = m.currentItem == item.id
            let done = (item.w1 ?? 0) <= m.cursor && !current
            VStack(alignment: .leading, spacing: 6) {
                Text(sayText(item, size: m.fontSize))
                    .lineSpacing(m.fontSize * 0.25)
                    .fixedSize(horizontal: false, vertical: true)
                    .opacity(done ? 0.42 : 1)
                if let ts = m.takes[item.id], !ts.isEmpty {
                    TakeStrip(item: item, takes: ts)
                }
            }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 6).padding(.horizontal, 12)
                .background(RoundedRectangle(cornerRadius: 8).fill(current ? Color.accentColor.opacity(0.16) : Color.clear))
                .overlay(alignment: .leading) {
                    if current { RoundedRectangle(cornerRadius: 2).fill(Color.accentColor).frame(width: 4) }
                }
                .contentShape(Rectangle())
                .onTapGesture { if let w0 = item.w0 { m.setCursor(w0) } }
                .help("Click to move the cursor here")
        case "gap":
            Text("[ listener ]").font(.system(size: m.fontSize * 0.62).italic())
                .foregroundStyle(Color.purple.opacity(0.65)).padding(.leading, 12)
        default:
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                if let c = item.cues, !c.isEmpty { Text("♪ " + c.joined(separator: "; ")).foregroundStyle(.orange) }
                if let v = item.nonverbals, !v.isEmpty { Text("[" + v.joined(separator: "; ") + "]").italic().foregroundStyle(.purple) }
                if let s = item.scene, !s.isEmpty { Text("(" + s + ")").italic().foregroundStyle(.secondary) }
            }
            .font(.system(size: m.fontSize * 0.68)).padding(.leading, 12)
        }
    }
}

struct TeleprompterView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        if let d = m.doc {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: m.fontSize * 0.45) {
                        ForEach(d.items) { ItemRow(item: $0).id($0.id) }
                    }
                    .padding(.horizontal, 36).padding(.vertical, 28)
                    .frame(maxWidth: 940, alignment: .leading)
                    .frame(maxWidth: .infinity)
                }
                .onChange(of: m.currentItem) { _, id in
                    guard let id else { return }
                    withAnimation(.easeInOut(duration: 0.35)) { proxy.scrollTo(id, anchor: UnitPoint(x: 0.5, y: 0.3)) }
                }
                .onChange(of: m.takes) { _, _ in
                    // a waveform appearing above shifts the text; keep the line you're reading in place
                    guard m.phase == .recording, m.followLive, let id = m.currentItem else { return }
                    withAnimation(.easeInOut(duration: 0.25)) { proxy.scrollTo(id, anchor: UnitPoint(x: 0.5, y: 0.3)) }
                }
            }
        } else {
            ContentUnavailableView("No script loaded", systemImage: "text.alignleft",
                                   description: Text("Pick a project, or import one with the ↓ button."))
        }
    }
}

struct JobBanner: View {
    let job: JobProgress
    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { _ in
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline) {
                    Text(job.stage.isEmpty ? job.title : job.stage).font(.headline)
                    if job.steps > 1 {
                        Text("step \(job.step) of \(job.steps)").foregroundStyle(.secondary)
                    }
                    Spacer()
                    Text(String(format: "%.0f%%", job.frac * 100)).monospacedDigit()
                }
                ProgressView(value: job.frac).progressViewStyle(.linear)
                HStack {
                    Text(job.detail.isEmpty ? " " : job.detail).foregroundStyle(.secondary)
                    Spacer()
                    if let eta = job.eta { Text(eta).foregroundStyle(.secondary).monospacedDigit() }
                    Text(timeString(Date().timeIntervalSince(job.started))).foregroundStyle(.tertiary).monospacedDigit()
                }
                .font(.callout)
                if job.steps > 1 {
                    HStack(spacing: 3) {
                        ForEach(1...job.steps, id: \.self) { k in
                            Capsule().fill(k < job.step ? Color.accentColor : (k == job.step ? Color.accentColor.opacity(0.45) : Color.secondary.opacity(0.2)))
                                .frame(height: 3)
                        }
                    }
                }
            }
            .padding(14)
            .background(Color(nsColor: .controlBackgroundColor))
        }
    }
}

struct LogView: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        VStack(spacing: 0) {
            if let j = m.job { JobBanner(job: j); Divider() }
            logBody
        }
    }

    var logBody: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(m.log.isEmpty ? "Nothing yet." : m.log)
                        .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Color.clear.frame(height: 1).id("end")
                }
                .padding(14)
            }
            .onChange(of: m.log) { _, _ in proxy.scrollTo("end", anchor: .bottom) }
        }
    }
}

struct StatusBar: View {
    @EnvironmentObject var m: AppModel
    var body: some View {
        HStack(spacing: 14) {
            Toggle("Follow my voice", isOn: $m.followLive).toggleStyle(.checkbox)
            if let f = m.flash {
                Label(f, systemImage: "checkmark.circle.fill").foregroundStyle(.green).lineLimit(1).truncationMode(.middle)
            } else {
                Text(m.heard.isEmpty ? " " : "heard: \(m.heard)").lineLimit(1).truncationMode(.head)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button { m.nudge(-1) } label: { Image(systemName: "chevron.up") }
                .keyboardShortcut(.upArrow, modifiers: .command).help("Cursor up a line (⌘↑)")
            Button { m.nudge(1) } label: { Image(systemName: "chevron.down") }
                .keyboardShortcut(.downArrow, modifiers: .command).help("Cursor down a line (⌘↓)")
            Image(systemName: "textformat.size.smaller")
            Slider(value: $m.fontSize, in: 14...44).frame(width: 110)
            Image(systemName: "textformat.size.larger")
            Button { m.revealProject() } label: { Image(systemName: "folder") }.help("Show project in Finder")
        }
        .font(.callout).padding(.horizontal, 14).padding(.vertical, 6)
    }
}

struct ImportSheet: View {
    @EnvironmentObject var m: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var name = ""
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Import a script").font(.headline)
            HStack {
                TextField("scriptbin.works or AO3 link, or path to a file", text: $url)
                Button("Choose File…") { if let p = m.chooseScriptFile() { url = p } }
            }
            .frame(width: 440)
            Text("For an AO3 work that Booth can't open, use Download ▸ HTML on its page and choose that file. A link to one chapter imports only that chapter.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).frame(width: 440, alignment: .leading)
            TextField("Project name", text: $name)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Import") { m.importScript(url: url, name: name); dismiss() }
                    .keyboardShortcut(.defaultAction).disabled(url.isEmpty || name.isEmpty)
            }
        }
        .padding(20)
    }
}
