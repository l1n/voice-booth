import AppKit
import AVFoundation
import Foundation
import SwiftUI
import UniformTypeIdentifiers

enum Phase: Equatable { case idle, roomTone(Int), recording, processing }
enum Pane: String, CaseIterable, Identifiable { case script = "Script", review = "Review", log = "Log"; var id: String { rawValue } }
struct PlayRef: Equatable { let item: Int; let take: Int }

/// Progress of a running `booth` command (from its @@progress lines).
struct JobProgress: Equatable {
    var title: String
    var stage = ""
    var step = 0
    var steps = 0
    var frac = 0.0
    var detail = ""
    var started = Date()
    var stageStarted = Date()

    /// Rough time left in the current stage.
    var eta: String? {
        let el = Date().timeIntervalSince(stageStarted)
        guard frac > 0.04, frac < 0.995, el > 3 else { return nil }
        let left = el / frac * (1 - frac)
        return left < 60 ? "\(Int(left.rounded())) s left" : "\(Int(left / 60)) min \(Int(left) % 60) s left"
    }
}

@MainActor
final class AppModel: ObservableObject {
    let root: URL
    @Published var projects: [String] = []
    /// A project: its folder name under projects/, or an absolute path for one saved elsewhere.
    @Published var project: String? { didSet { if project != oldValue { noteRecent(); Task { await loadProject() } } } }
    @Published var recentProjects: [String] = UserDefaults.standard.stringArray(forKey: "recentProjects") ?? []
    @Published var showImport = false
    @Published var showPublish = false
    @Published var publishDraft: PublishDraft?
    @Published var findingOnSoundgasm = false
    /// A short confirmation shown in the status bar ("Saved", "Exported …").
    @Published var flash: String?
    @Published var doc: ScriptDoc?
    @Published var cursor = 0 { didSet { updateCurrentItem() } }
    @Published var currentItem: Int?
    @Published var phase: Phase = .idle { didSet { DockIcon.set(recording: isRecording) } }
    @Published var elapsed: Double = 0
    @Published var rmsDB: Float = -90
    @Published var peakDB: Float = -90
    @Published var markers: [Double] = []
    @Published var heard = ""
    @Published var clapFlash = false
    @Published var log = ""
    @Published var reviewURL: URL?
    @Published var reviewVersion = 0
    @Published var pane: Pane = .script
    @Published var fontSize: Double = 22
    @Published var followLive = true
    @Published var alert: String?
    @Published var sessionCount = 0
    /// Per script line (item id): takes heard so far, last one current.
    @Published var takes: [Int: [Take]] = [:]
    @Published var envVersion = 0
    @Published var playing: PlayRef?
    @Published var playProgress: Double = 0
    @Published var job: JobProgress?

    /// Peak envelopes by session name (the live one grows while recording).
    var envelopes: [String: Envelope] = [:]
    var liveSession: String?
    private var aligner: LiveAligner?
    private var player: AVAudioPlayer?
    private var playTimer: Timer?
    private let recorder = Recorder()
    private lazy var whisper = WhisperServer()
    private var sessionDir: URL?
    private var roomToneEnd: Double = 0
    private var ticker: Timer?
    private var asrTask: Task<Void, Never>?
    private let roomToneSeconds = 3
    let editor: EditorModel

    init() {
        root = BoothPaths.current.data
        editor = EditorModel(root: root)
        refreshProjects()
        project = projects.first
        editor.runBooth = { [weak self] args in
            guard let self else { return (-1, "", "") }
            return await self.runBooth(args, capture: true)
        }
        recorder.onLevel = { [weak self] r, p in Task { @MainActor in self?.rmsDB = r; self?.peakDB = p } }
        recorder.onClap = { [weak self] in
            Task { @MainActor in
                guard let self else { return }
                self.flashClap()
                if self.phase == .recording { self.aligner?.mark(self.recorder.elapsed, explicit: false) }
            }
        }
    }

    nonisolated static func findRoot() -> URL {
        let fm = FileManager.default
        var candidates: [URL] = []
        if let p = UserDefaults.standard.string(forKey: "rootPath") { candidates.append(URL(fileURLWithPath: p)) }
        candidates.append(Bundle.main.bundleURL.deletingLastPathComponent())
        candidates.append(fm.homeDirectoryForCurrentUser.appendingPathComponent("Downloads/voice-booth"))
        return candidates.first { fm.fileExists(atPath: $0.appendingPathComponent("booth").path) } ?? candidates.last!
    }

    var projectDir: URL? { project.map(dir(of:)) }
    func dir(of p: String) -> URL { p.hasPrefix("/") ? URL(fileURLWithPath: p) : root.appendingPathComponent("projects/\(p)") }
    func displayName(_ p: String) -> String { p.hasPrefix("/") ? "\(URL(fileURLWithPath: p).lastPathComponent) — \(URL(fileURLWithPath: p).deletingLastPathComponent().lastPathComponent)" : p }
    /// How a project folder is referred to: by name if it lives in projects/, else by path.
    func id(for url: URL) -> String {
        let projects = root.appendingPathComponent("projects").standardizedFileURL.path
        return url.deletingLastPathComponent().standardizedFileURL.path == projects ? url.lastPathComponent : url.standardizedFileURL.path
    }
    var isRecording: Bool { if case .idle = phase { return false }; if case .processing = phase { return false }; return true }
    var isBusy: Bool { phase != .idle }

    // MARK: projects / script

    func refreshProjects() {
        let dir = root.appendingPathComponent("projects")
        let names = (try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []
        let inside = names.filter { !$0.hasPrefix("_") && !$0.hasPrefix(".")
            && FileManager.default.fileExists(atPath: dir.appendingPathComponent("\($0)/script.md").path) }.sorted()
        let outside = (UserDefaults.standard.stringArray(forKey: "externalProjects") ?? [])
            .filter { FileManager.default.fileExists(atPath: "\($0)/script.md") }
        projects = inside + outside
        if let p = project, !projects.contains(p) { projects.append(p) }
    }

    private func register(_ p: String) {
        guard p.hasPrefix("/"), !BoothPaths.sandboxed else { return }
        var ext = UserDefaults.standard.stringArray(forKey: "externalProjects") ?? []
        if !ext.contains(p) { ext.append(p); UserDefaults.standard.set(ext, forKey: "externalProjects") }
    }

    private func noteRecent() {
        guard let p = project else { return }
        recentProjects = ([p] + recentProjects.filter { $0 != p }).prefix(10).map { $0 }
        UserDefaults.standard.set(recentProjects, forKey: "recentProjects")
    }

    func clearRecents() { recentProjects = []; UserDefaults.standard.set([String](), forKey: "recentProjects") }

    func showFlash(_ s: String) {
        flash = s
        Task { try? await Task.sleep(for: .seconds(4)); if flash == s { flash = nil } }
    }

    // MARK: File menu (modelled on Audacity's)

    func openProject() {
        let panel = NSOpenPanel()
        panel.title = "Open Project"
        panel.message = "Choose a Booth project folder (the one with script.md in it)."
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.directoryURL = root.appendingPathComponent("projects")
        guard panel.runModal() == .OK, var url = panel.url else { return }
        if url.lastPathComponent == "script.md" { url = url.deletingLastPathComponent() }
        guard FileManager.default.fileExists(atPath: url.appendingPathComponent("script.md").path) else {
            alert = "That folder isn't a Booth project (it has no script.md). To start one, use File ▸ New Project from Script…"
            return
        }
        let lib = BoothPaths.current.projects.standardizedFileURL.path
        if BoothPaths.sandboxed && url.deletingLastPathComponent().standardizedFileURL.path != lib {
            // the sandboxed app's tools only reach its library, so bring the project in
            let dest = freeName(in: BoothPaths.current.projects, url.lastPathComponent)
            copyProject(url, to: dest, title: "Copying into your library") { [self] in
                open(id(for: dest))
                showFlash("Copied \(url.lastPathComponent) into your Booth library — the original is unchanged")
            }
            return
        }
        open(id(for: url))
    }

    /// `name`, or `name 2`, `name 3`... — the first that's free in `dir`.
    func freeName(in dir: URL, _ name: String) -> URL {
        var n = 1, u = dir.appendingPathComponent(name)
        while FileManager.default.fileExists(atPath: u.path) { n += 1; u = dir.appendingPathComponent("\(name) \(n)") }
        return u
    }

    /// Copy a project folder (cloned on APFS, so usually instant) with progress, then `done`.
    func copyProject(_ src: URL, to dest: URL, title: String, done: @escaping () -> Void) {
        phase = .processing
        job = JobProgress(title: title)
        Task {
            let err: String? = await Task.detached {
                do { try FileManager.default.copyItem(at: src, to: dest); return nil } catch { return error.localizedDescription }
            }.value
            job = nil
            phase = .idle
            if let err { alert = "Couldn't copy the project: \(err)"; return }
            done()
        }
    }

    func open(_ p: String) {
        guard FileManager.default.fileExists(atPath: dir(of: p).appendingPathComponent("script.md").path) else {
            alert = "\(displayName(p)) isn't there any more."
            recentProjects.removeAll { $0 == p }
            UserDefaults.standard.set(recentProjects, forKey: "recentProjects")
            return
        }
        register(p)
        refreshProjects()
        project = p
    }

    /// Everything is saved as it happens; this makes sure and says so.
    func saveProject() {
        editor.flush()
        showFlash(isRecording ? "Saved — the recording is written as it goes" : "Saved — recordings and edits are saved as you go")
    }

    /// Save Project As… (switches to the copy) or Back Up Project… (stays here): a full copy of the
    /// project folder — recordings, edits, profile choice, mix. Clones on APFS, so it's instant.
    func saveProjectAs(backup: Bool) {
        guard let src = projectDir, let cur = project, phase == .idle else {
            if isRecording { alert = "Stop recording first." }
            return
        }
        editor.flush()
        editor.stop()
        stopPlayback()
        let panel = NSSavePanel()
        panel.title = backup ? "Back Up Project" : "Save Project As"
        panel.prompt = backup ? "Back Up" : "Save"
        panel.message = backup ? "Saves a full copy (recordings, edits, mix) and keeps working on this one."
                               : "Saves a full copy (recordings, edits, mix) and continues in the copy."
        panel.canCreateDirectories = true
        panel.directoryURL = src.deletingLastPathComponent()
        let stamp = DateFormatter(); stamp.dateFormat = "yyyy-MM-dd"
        panel.nameFieldStringValue = src.lastPathComponent + (backup ? "-backup-\(stamp.string(from: Date()))" : "-copy")
        guard panel.runModal() == .OK, let dest = panel.url else { return }
        if FileManager.default.fileExists(atPath: dest.path) {
            alert = "\(dest.lastPathComponent) already exists there. Pick another name — Booth won't overwrite a folder."
            return
        }
        let outside = BoothPaths.sandboxed
            && dest.deletingLastPathComponent().standardizedFileURL.path != BoothPaths.current.projects.standardizedFileURL.path
        copyProject(src, to: dest, title: backup ? "Backing up" : "Saving a copy") { [self] in
            let newID = id(for: dest)
            register(newID)
            refreshProjects()
            if backup {
                showFlash("Backed up to \(dest.path)")
            } else if outside {
                // the sandboxed app can only work on projects in its library
                showFlash("Saved a copy to \(dest.path). Booth works on projects in its library, so you're still in \(displayName(cur)).")
            } else {
                project = newID
                showFlash("Saved as \(displayName(newID)) — you're now working in the copy (\(displayName(cur)) is unchanged)")
            }
        }
    }

    /// Download the whisper models if any are missing (the standalone app's first launch, or a
    /// fresh checkout). Progress shows like a build.
    func ensureModels(userAsked: Bool = false) {
        let missing = BoothPaths.current.missingModels
        if missing.isEmpty {
            if userAsked { showFlash("The speech models are already downloaded") }
            return
        }
        guard phase == .idle else { return }
        phase = .processing
        job = JobProgress(title: "Downloading speech models")
        Task {
            let (code, _, err) = await runBooth(["models"], capture: false)
            job = nil
            phase = .idle
            if code == 0 {
                showFlash("Speech models ready")
            } else {
                alert = "Couldn't download the speech models. Check your connection, then use File ▸ Download Speech Models… to try again.\n\(err.suffix(300))"
            }
        }
    }

    /// The Freesound API key (for sound effects), kept in the data folder, readable only by you.
    func setFreesoundKey() {
        let a = NSAlert()
        a.messageText = "Freesound API key"
        a.informativeText = "Booth finds sound effects for your scripts on Freesound. Get a free key at freesound.org/apiv2/apply and paste it here. It's stored only on this Mac."
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 340, height: 24))
        a.accessoryView = field
        a.addButton(withTitle: "Save")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = field
        guard a.runModal() == .alertFirstButtonReturn else { return }
        let key = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else { return }
        let url = root.appendingPathComponent(".freesound_key")
        do {
            try key.write(to: url, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            showFlash("Freesound key saved")
        } catch {
            alert = "Couldn't save the key: \(error.localizedDescription)"
        }
    }

    /// Import ▸ Audio…: a recording made elsewhere becomes a new session of this project.
    func importAudio() {
        guard let name = project, phase == .idle else { return }
        let panel = NSOpenPanel()
        panel.title = "Import Audio"
        panel.message = "Add a recording of this script made elsewhere. It becomes a new session; Build & Master picks the takes from it like any other."
        panel.allowedContentTypes = [.audio]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        phase = .processing
        job = JobProgress(title: "Importing audio")
        Task {
            // the app may read what you picked; its tools only reach the library, so stage a copy
            let staged = BoothPaths.current.staging("inbox").appendingPathComponent(url.lastPathComponent)
            try? FileManager.default.removeItem(at: staged)
            let copied: String? = await Task.detached {
                do { try FileManager.default.copyItem(at: url, to: staged); return nil } catch { return error.localizedDescription }
            }.value
            if let copied { job = nil; phase = .idle; alert = "Couldn't read \(url.lastPathComponent): \(copied)"; return }
            let (code, out, err) = await runBooth(["import-audio", name, staged.path], capture: true)
            try? FileManager.default.removeItem(at: staged)
            job = nil
            phase = .idle
            if code == 0 {
                countSessions()
                loadSessionTakes()
                showFlash(out.trimmingCharacters(in: .whitespacesAndNewlines))
            } else {
                alert = "Import failed.\n\(err.suffix(400))"
            }
        }
    }

    /// Export ▸ Export Selected Audio…: the words selected in Review, as they sound in the master.
    func exportSelection() {
        let ed = editor
        let live = ed.selected.filter { !ed.words[$0].cut }
        guard let a = live.first, let b = live.last else {
            alert = "Select some words in the Review tab first."
            pane = .review
            return
        }
        exportMaster(range: (max(0, ed.words[a].t0 - 0.15), ed.words[b].t1 + 0.4))
    }

    func loadProject() async {
        guard let name = project else { doc = nil; return }
        let (code, out, err) = await runBooth(["export-script", name], capture: true)
        guard code == 0, let data = out.data(using: .utf8),
              let d = try? JSONDecoder().decode(ScriptDoc.self, from: data) else {
            alert = "Couldn't load the script for \(name).\n\(err.suffix(400))"
            return
        }
        stopPlayback()
        doc = d
        aligner = LiveAligner(doc: d)
        envelopes = [:]
        cursor = 0
        countSessions()
        loadSessionTakes()
        loadReview()
    }

    func countSessions() {
        guard let p = projectDir else { sessionCount = 0; return }
        let s = (try? FileManager.default.contentsOfDirectory(atPath: p.appendingPathComponent("sessions").path)) ?? []
        sessionCount = s.filter { !$0.hasPrefix(".") }.count
    }

    func loadReview() {
        guard let p = projectDir else { return }
        let u = p.appendingPathComponent("build/review.html")
        reviewURL = FileManager.default.fileExists(atPath: u.path) ? u : nil
        reviewVersion += 1
        editor.load(projectDir: p)
    }

    /// The soundgasm name behind the project's mic profile, as a first guess at the artist tag.
    func defaultArtist() -> String? {
        guard let name = editor.profile,
              let d = try? Data(contentsOf: root.appendingPathComponent("profiles/\(name).json")),
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              let src = o["source"] as? String,
              let r = src.range(of: #"soundgasm\.net/u/([^/]+)"#, options: .regularExpression) else { return nil }
        return String(src[r]).components(separatedBy: "/u/").last
    }

    /// There's a finished mix to export (Build & Master has run).
    var hasMix: Bool {
        guard let p = projectDir else { return false }
        return FileManager.default.fileExists(atPath: p.appendingPathComponent("build/master.mp3").path)
    }

    static let exportFormats: [(ext: String, label: String)] = [
        ("mp3", "MP3 (VBR V0)"), ("m4a", "M4A (AAC 256 kbps)"), ("wav", "WAV (24-bit)"), ("flac", "FLAC (lossless)"),
    ]

    /// Save the master somewhere, in a chosen format, mastered from the lossless mix (⌘E).
    func exportMaster(preset: String? = nil, range: (Double, Double)? = nil) {
        guard let name = project, phase == .idle else { return }
        guard hasMix else { alert = "Nothing to export yet — press Build & Master first."; return }
        editor.stop()
        stopPlayback()
        Task {
            let (_, out, _) = await runBooth(["export", name, "--name-only"], capture: true)
            var stem = out.trimmingCharacters(in: .whitespacesAndNewlines)
            if let range { stem += String(format: " (excerpt %@)", timeString(range.0).replacingOccurrences(of: ":", with: "."))  }
            let panel = NSSavePanel()
            panel.title = range == nil ? "Export Audio" : "Export Selected Audio"
            panel.message = "Mastered to -16 LUFS / -1.5 dBTP in the format you pick. Recordings and edits are saved automatically."
            panel.canCreateDirectories = true
            panel.isExtensionHidden = false
            let fmts = AppModel.exportFormats
            let last = preset ?? UserDefaults.standard.string(forKey: "exportFormat") ?? "mp3"
            var chosen = fmts.firstIndex { $0.ext == last } ?? 0
            panel.nameFieldStringValue = (stem.isEmpty ? name : stem) + "." + fmts[chosen].ext
            let popup = NSPopUpButton(frame: .zero, pullsDown: false)
            popup.addItems(withTitles: fmts.map(\.label))
            popup.selectItem(at: chosen)
            let watcher = PopupWatcher { i in
                chosen = i
                let base = (panel.nameFieldStringValue as NSString).deletingPathExtension
                panel.nameFieldStringValue = base + "." + fmts[i].ext
            }
            popup.target = watcher
            popup.action = #selector(PopupWatcher.changed(_:))
            let artist = NSTextField(string: UserDefaults.standard.string(forKey: "exportArtist") ?? defaultArtist() ?? "")
            artist.placeholderString = "Performer"
            artist.widthAnchor.constraint(equalToConstant: 180).isActive = true
            let row = NSStackView(views: [NSTextField(labelWithString: "Format:"), popup,
                                          NSTextField(labelWithString: "Artist:"), artist])
            row.spacing = 8
            row.edgeInsets = NSEdgeInsets(top: 8, left: 12, bottom: 8, right: 12)
            panel.accessoryView = row
            guard panel.runModal() == .OK, var url = panel.url else { return }
            withExtendedLifetime(watcher) {}
            let ext = fmts[chosen].ext
            if url.pathExtension.lowercased() != ext { url = url.deletingPathExtension().appendingPathExtension(ext) }
            UserDefaults.standard.set(ext, forKey: "exportFormat")
            let who = artist.stringValue.trimmingCharacters(in: .whitespaces)
            UserDefaults.standard.set(who, forKey: "exportArtist")
            phase = .processing
            job = JobProgress(title: "Exporting")
            appendLog("\n$ booth export \(name) --to \(url.path)\n")
            // exported inside the library (all the sandboxed tools can reach), then moved to `url`
            let staged = BoothPaths.current.staging("outbox").appendingPathComponent(url.lastPathComponent)
            try? FileManager.default.removeItem(at: staged)
            var args = ["export", name, "--to", staged.path, "--format", ext]
            if !who.isEmpty { args += ["--artist", who] }
            if let range { args += ["--start", String(format: "%.3f", range.0), "--end", String(format: "%.3f", range.1)] }
            var (code, _, err) = await runBooth(args, capture: false)
            if code == 0 {
                do {
                    if FileManager.default.fileExists(atPath: url.path) { try FileManager.default.removeItem(at: url) }
                    try FileManager.default.moveItem(at: staged, to: url)
                } catch {
                    code = 1
                    err = "Couldn't save it to \(url.path): \(error.localizedDescription)"
                    try? FileManager.default.removeItem(at: staged)
                }
            }
            job = nil
            phase = .idle
            if code == 0 {
                appendLog("\nExported \(url.path)\n")
                showFlash("Exported \(url.lastPathComponent)")
                NSWorkspace.shared.activateFileViewerSelecting([url])
            } else {
                alert = "Export failed.\n\(err.suffix(400))"
            }
        }
    }

    func openReport() {
        if let u = reviewURL { NSWorkspace.shared.open(u) }
    }

    func setCursor(_ w: Int) {
        cursor = w
        aligner?.pos = w
    }

    func nudge(_ lines: Int) {
        guard let d = doc else { return }
        let says = d.items.filter { $0.kind == "say" && ($0.w1 ?? 0) > ($0.w0 ?? 0) }
        guard let idx = says.firstIndex(where: { $0.id == currentItem }) ?? says.indices.first else { return }
        let j = max(0, min(says.count - 1, idx + lines))
        setCursor(says[j].w0 ?? 0)
    }

    private func updateCurrentItem() {
        guard let d = doc else { currentItem = nil; return }
        if let it = d.items.first(where: { $0.kind == "say" && ($0.w0 ?? 0) <= cursor && cursor < ($0.w1 ?? 0) }) {
            currentItem = it.id
        } else {
            currentItem = d.items.last(where: { $0.kind == "say" && ($0.w1 ?? 0) <= cursor })?.id
                ?? d.items.first(where: { $0.kind == "say" })?.id
        }
    }

    // MARK: recording

    func toggleRecord() {
        if isRecording { stopRecording() } else { Task { await startRecording() } }
    }

    func startRecording() async {
        guard let p = projectDir, phase == .idle else { return }
        stopPlayback()
        let ok = await AVCaptureDevice.requestAccess(for: .audio)
        guard ok else {
            alert = "Microphone access is off for Booth. Turn it on in System Settings → Privacy & Security → Microphone."
            return
        }
        let fmt = DateFormatter(); fmt.dateFormat = "yyyyMMdd-HHmmss"
        let dir = p.appendingPathComponent("sessions/\(fmt.string(from: Date()))")
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try recorder.startEngine(url: dir.appendingPathComponent("audio.caf"))
        } catch {
            alert = "Couldn't start recording: \(error.localizedDescription)"
            return
        }
        try? whisper.start()
        sessionDir = dir
        liveSession = dir.lastPathComponent
        envelopes[dir.lastPathComponent] = recorder.envelope
        aligner?.beginSession(dir.lastPathComponent)
        markers = []
        heard = ""
        elapsed = 0
        phase = .roomTone(roomToneSeconds)
        pane = .script
        ticker = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
        asrTask = Task { [weak self] in await self?.liveLoop() }
    }

    private func tick() {
        elapsed = recorder.elapsed
        if case .roomTone = phase {
            let left = roomToneSeconds - Int(elapsed)
            if left <= 0 { roomToneEnd = elapsed; phase = .recording } else { phase = .roomTone(left) }
        }
    }

    private func liveLoop() async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard phase == .recording, let (wav, start) = recorder.recentWAV() else { continue }
            guard let res = await whisper.transcribe(wav: wav, offset: start), phase == .recording else { continue }
            if !res.text.isEmpty { heard = res.text }
            guard let al = aligner else { continue }
            if al.ingest(res.words, windowStart: start) { takes = al.takes }
            if followLive && al.pos != cursor { cursor = al.pos }
        }
    }

    func markRetake() {
        guard phase == .recording else { return }
        let t = (recorder.elapsed * 1000).rounded() / 1000
        markers.append(t)
        aligner?.mark(t, explicit: true)
        flashClap()
    }

    private func flashClap() {
        clapFlash = true
        Task { try? await Task.sleep(nanoseconds: 350_000_000); clapFlash = false }
    }

    func stopRecording() {
        guard isRecording, let dir = sessionDir else { return }
        ticker?.invalidate(); ticker = nil
        asrTask?.cancel(); asrTask = nil
        let dur = recorder.elapsed
        recorder.stop()
        let rtEnd = roomToneEnd > 0 ? roomToneEnd : min(dur, Double(roomToneSeconds))
        let iso = DateFormatter(); iso.dateFormat = "yyyy-MM-dd HH:mm:ss"
        let meta: [String: Any] = [
            "sr": 48000, "roomtone": [0.0, (rtEnd * 1000).rounded() / 1000], "markers": markers,
            "duration": (dur * 1000).rounded() / 1000, "live_model": "base.en",
            "recorded": iso.string(from: Date()), "source": "Booth.app",
        ]
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted]) {
            try? data.write(to: dir.appendingPathComponent("session.json"))
        }
        if let al = aligner {
            let enc = JSONEncoder()
            enc.outputFormatting = [.sortedKeys]
            if let data = try? enc.encode(al.saved(session: dir.lastPathComponent)) {
                try? data.write(to: dir.appendingPathComponent("live_align.json"))
            }
            takes = al.takes
        }
        phase = .idle
        sessionDir = nil
        liveSession = nil
        countSessions()
        appendLog("Saved session \(dir.lastPathComponent): \(String(format: "%.1f", dur)) s, \(markers.count) retake marker(s)\n")
    }

    // MARK: takes / waveforms

    /// Replay the live alignment saved with earlier sessions, oldest first.
    func loadSessionTakes() {
        guard let p = projectDir, let al = aligner else { takes = [:]; return }
        let sdir = p.appendingPathComponent("sessions")
        let names = ((try? FileManager.default.contentsOfDirectory(atPath: sdir.path)) ?? [])
            .filter { !$0.hasPrefix(".") }.sorted()
        for s in names {
            let f = sdir.appendingPathComponent("\(s)/live_align.json")
            guard let data = try? Data(contentsOf: f),
                  let saved = try? JSONDecoder().decode(SavedAlign.self, from: data) else { continue }
            al.load(session: s, saved: saved)
            loadEnvelope(session: s)
        }
        takes = al.takes
    }

    func audioURL(session s: String) -> URL? {
        guard let p = projectDir else { return nil }
        return ["caf", "flac", "wav"].map { p.appendingPathComponent("sessions/\(s)/audio.\($0)") }
            .first { FileManager.default.fileExists(atPath: $0.path) }
    }

    func loadEnvelope(session s: String) {
        guard envelopes[s] == nil, let url = audioURL(session: s) else { return }
        let proj = project
        Task.detached(priority: .utility) {
            let env = Envelope.load(url: url)
            await MainActor.run {
                guard let env, self.project == proj, self.envelopes[s] == nil else { return }
                self.envelopes[s] = env
                self.envVersion += 1
            }
        }
    }

    /// A take widened to the voiced audio around it (the live, still-growing end is left alone).
    func snapped(_ t: Take) -> Take {
        guard let env = envelopes[t.session] else { return t }
        let growing = t.session == liveSession && env.duration - t.t1 < 1.0
        let (a, b) = env.snap(t.t0, t.t1, snapEnd: !growing)
        return Take(session: t.session, t0: a, t1: b)
    }

    /// Play one take of a line from its session audio (click again to stop).
    func playTake(item: Int, index: Int) {
        guard !isRecording, let ts = takes[item], index < ts.count else { return }
        let ref = PlayRef(item: item, take: index)
        if playing == ref { stopPlayback(); return }
        stopPlayback()
        let t = snapped(ts[index])
        guard let url = audioURL(session: t.session), let p = try? AVAudioPlayer(contentsOf: url) else {
            alert = "Couldn't open the audio for session \(t.session)."
            return
        }
        p.currentTime = max(0, t.t0 - 0.05)
        p.play()
        player = p
        playing = ref
        playProgress = 0
        playTimer = Timer.scheduledTimer(withTimeInterval: 1.0 / 30, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, let p = self.player else { return }
                self.playProgress = (p.currentTime - t.t0) / max(0.05, t.t1 - t.t0)
                if !p.isPlaying || p.currentTime >= t.t1 + 0.3 { self.stopPlayback() }
            }
        }
    }

    func stopPlayback() {
        playTimer?.invalidate(); playTimer = nil
        player?.stop(); player = nil
        playing = nil
    }

    // MARK: pipeline

    func buildAndMaster() { runAll(title: "Build & Master", showLog: true) }

    /// Re-render with the review editor's edits, staying in the editor (progress shows on top).
    func applyEdits() { runAll(title: "Applying edits", showLog: false) }

    private func runAll(title: String, showLog: Bool) {
        guard let name = project, phase == .idle else { return }
        editor.stop()
        stopPlayback()
        phase = .processing
        if showLog { pane = .log }
        job = JobProgress(title: title)
        appendLog("\n$ booth all \(name)\n")
        Task {
            let (code, _, _) = await runBooth(["all", name], capture: false)
            job = nil
            phase = .idle
            appendLog(code == 0 ? "\nDone.\n" : "\nFailed (exit \(code)).\n")
            loadReview()
            if code == 0 { pane = .review } else { pane = .log }
        }
    }

    /// A script (.md) or a work saved from AO3 (.html), for the import sheet.
    func chooseScriptFile() -> String? {
        let panel = NSOpenPanel()
        panel.title = "Choose a Script"
        panel.message = "Choose a Markdown script, or a work saved from AO3 with Download ▸ HTML."
        guard panel.runModal() == .OK, let u = panel.url else { return nil }
        return u.path
    }

    func importScript(url: String, name: String) {
        let clean = name.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: " ", with: "-")
        guard !url.isEmpty, !clean.isEmpty, phase == .idle else { return }
        phase = .processing
        pane = .log
        appendLog("\n$ booth new \(url) \(clean)\n")
        Task {
            var src = url, staged: URL?
            if BoothPaths.sandboxed && !url.contains("://") {
                // the app may read what you picked; its tools only reach the library, so stage a copy
                let from = URL(fileURLWithPath: (url as NSString).expandingTildeInPath)
                let to = BoothPaths.current.staging("inbox").appendingPathComponent(from.lastPathComponent)
                try? FileManager.default.removeItem(at: to)
                do { try FileManager.default.copyItem(at: from, to: to) } catch {
                    phase = .idle
                    alert = "Couldn't read \(from.lastPathComponent): \(error.localizedDescription)"
                    return
                }
                src = to.path
                staged = to
            }
            let (code, _, err) = await runBooth(["new", src, clean], capture: false)
            if let staged { try? FileManager.default.removeItem(at: staged) }
            phase = .idle
            refreshProjects()
            if code != 0 { alert = "Couldn't import that.\n" + err.trimmingCharacters(in: .whitespacesAndNewlines).suffix(400) }
            if code == 0 { project = clean; pane = .script; showFlash("Created project \(clean)") }
        }
    }

    func revealProject() {
        if let p = projectDir { NSWorkspace.shared.activateFileViewerSelecting([p]) }
    }

    func appendLog(_ s: String) { log += s }

    /// One line of `booth` output: progress updates drive the bar, the rest goes to the log.
    func handleOutput(_ line: String) {
        if line.hasPrefix("@@progress "),
           let d = line.dropFirst(11).data(using: .utf8),
           let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
            var j = job ?? JobProgress(title: "Working")
            let stage = o["stage"] as? String ?? ""
            if stage != j.stage { j.stage = stage; j.stageStarted = Date() }
            j.step = o["step"] as? Int ?? j.step
            j.steps = o["steps"] as? Int ?? j.steps
            j.frac = (o["frac"] as? NSNumber)?.doubleValue ?? j.frac
            j.detail = o["detail"] as? String ?? ""
            job = j
            return
        }
        appendLog(line + "\n")
    }

    /// Run the `booth` launcher. capture=true returns stdout; otherwise streams into the log.
    func runBooth(_ args: [String], capture: Bool) async -> (Int32, String, String) {
        let p = Process()
        p.executableURL = BoothPaths.current.launcher
        p.arguments = args
        p.currentDirectoryURL = root
        var env = ProcessInfo.processInfo.environment
        let user = NSUserName()
        env["PATH"] = BoothPaths.current.bundled ? "/usr/bin:/bin:/usr/sbin:/sbin"
            : "/etc/profiles/per-user/\(user)/bin:/run/current-system/sw/bin:/nix/var/nix/profiles/default/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONUNBUFFERED"] = "1"
        env["BOOTH_PROGRESS"] = "1"
        for (k, v) in BoothPaths.current.env { env[k] = v }
        p.environment = env
        let outPipe = Pipe(), errPipe = Pipe()
        p.standardOutput = outPipe
        p.standardError = errPipe
        let outBox = DataBox(), errBox = DataBox()
        for (pipe, box) in [(outPipe, outBox), (errPipe, errBox)] {
            let lines = LineSplitter()
            pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
                let chunk = h.availableData
                guard !chunk.isEmpty else { return }
                box.append(chunk)
                guard !capture else { return }
                let complete = lines.feed(chunk)
                Task { @MainActor in
                    for line in complete { self?.handleOutput(line) }
                }
            }
        }
        return await withCheckedContinuation { cont in
            p.terminationHandler = { proc in
                outPipe.fileHandleForReading.readabilityHandler = nil
                errPipe.fileHandleForReading.readabilityHandler = nil
                if let rest = try? outPipe.fileHandleForReading.readToEnd() { outBox.append(rest) }
                if let rest = try? errPipe.fileHandleForReading.readToEnd() { errBox.append(rest) }
                cont.resume(returning: (proc.terminationStatus, outBox.string, errBox.string))
            }
            do { try p.run() } catch {
                cont.resume(returning: (-1, "", "couldn't run booth: \(error.localizedDescription)"))
            }
        }
    }

    func shutdown() {
        stopPlayback()
        if isRecording { stopRecording() }
        whisper.stop()
    }
}

/// Splits a byte stream into complete UTF-8 lines.
final class PopupWatcher: NSObject {
    let onChange: (Int) -> Void
    init(_ f: @escaping (Int) -> Void) { onChange = f }
    @objc func changed(_ sender: NSPopUpButton) { onChange(sender.indexOfSelectedItem) }
}

final class LineSplitter: @unchecked Sendable {
    private var pending = Data()
    private let lock = NSLock()
    func feed(_ d: Data) -> [String] {
        lock.lock(); defer { lock.unlock() }
        pending.append(d)
        var out: [String] = []
        while let nl = pending.firstIndex(of: 0x0A) {
            out.append(String(decoding: pending[pending.startIndex..<nl], as: UTF8.self))
            pending.removeSubrange(pending.startIndex...nl)
        }
        return out
    }
}

final class DataBox: @unchecked Sendable {
    private var d = Data()
    private let lock = NSLock()
    func append(_ x: Data) { lock.lock(); d.append(x); lock.unlock() }
    var string: String { lock.lock(); defer { lock.unlock() }; return String(data: d, encoding: .utf8) ?? "" }
}
