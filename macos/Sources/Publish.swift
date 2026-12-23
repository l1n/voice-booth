import AppKit
import SwiftUI

/// `booth publish NAME --json`: the release's draft (see src/booth/publish.py).
struct PublishDraft: Decodable, Equatable {
    struct Rendered: Decodable, Equatable {
        var title: String
        var description: String
        var reddit_title: String
        var body: String
        var whysper_body: String?
    }
    var subreddits: [String]
    var soundgasm_url: String?
    var uploaded: String?
    var rendered: Rendered
    var reddit_urls: [String]
    var logged_in_as: String?
    var script_offer: String?
    var offer_search: String?
    var problems: [Problem]?
    var whysper_title: String?
    var whysper_tags: [String]?
    var whysper_url: String?
    var whysper_problems: [Problem]?
    var whysper_file: String?
    var whysper_login: Bool?
    var whysper_script: String?
    var ao3: AO3Post?
    /// A podfic's fields for AO3's New Work form (src/booth/ao3.py); nil for other projects.
    struct AO3Post: Decodable, Equatable {
        var title: String
        var summary: String
        var tags: [String]
        var body: String
        var inspired_by: String?
        var audio: String
        var url: String?
        var rating: String?
        var language: String?
        var warnings: [String]
        var fandoms: [String]
        var categories: [String]
        var relationships: [String]
        var characters: [String]
        var problems: [Problem]
    }
    /// What a subreddit's rules (publish.local.json) say about the post; blocking ones stop it.
    struct Problem: Decodable, Equatable, Hashable { var sub: String; var blocking: Bool; var message: String }
}

extension AppModel {
    /// File ▸ Publish…
    func openPublish() {
        guard let name = project else { return }
        guard hasMix else { alert = "Nothing to publish yet: press Build & Master first."; return }
        Task { if await loadPublishDraft(name) { showPublish = true } }
    }

    @discardableResult
    func loadPublishDraft(_ name: String) async -> Bool {
        let (code, out, err) = await runBooth(["publish", name, "--json"], capture: true)
        guard code == 0, let d = try? JSONDecoder().decode(PublishDraft.self, from: Data(out.utf8)) else {
            alert = "Couldn't prepare the post.\n\(err.suffix(400))"
            return false
        }
        publishDraft = d
        return true
    }

    /// The sheet's edits go into <project>/publish.json, which `booth publish` reads.
    func savePublish(title: String, description: String, redditTitle: String, body: String, subreddits: [String],
                     scriptOffer: String, whysperTitle: String, whysperTags: [String], whysperBody: String, whysperURL: String) {
        guard let dir = projectDir else { return }
        let u = dir.appendingPathComponent("publish.json")
        var d = (try? Data(contentsOf: u)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        d["title"] = title
        d["description"] = description
        d["reddit_title"] = redditTitle
        d["body"] = body
        d["subreddits"] = subreddits
        let offer = scriptOffer.trimmingCharacters(in: .whitespacesAndNewlines)
        d["script_offer"] = offer.isEmpty ? nil : offer
        d["whysper_title"] = whysperTitle
        d["whysper_tags"] = whysperTags
        d["whysper_body"] = whysperBody
        let wurl = whysperURL.trimmingCharacters(in: .whitespacesAndNewlines)
        d["whysper_url"] = wurl.hasPrefix("https://whysper.me/") ? wurl : nil
        if let data = try? JSONSerialization.data(withJSONObject: d, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: u, options: .atomic)
        }
    }

    /// The AO3 tab's edits. Only what you changed is kept, so the rest follows the audio's link and length.
    func saveAO3(title: String, summary: String, tags: [String], body: String, audio: String, url: String) {
        guard let dir = projectDir, let was = publishDraft?.ao3 else { return }
        let u = dir.appendingPathComponent("publish.json")
        var d = (try? Data(contentsOf: u)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        if title != was.title { d["ao3_title"] = title }
        if summary != was.summary { d["ao3_summary"] = summary }
        if tags != was.tags { d["ao3_tags"] = tags }
        if body != was.body { d["ao3_body"] = body }
        let a = audio.trimmingCharacters(in: .whitespacesAndNewlines), p = url.trimmingCharacters(in: .whitespacesAndNewlines)
        d["ao3_audio"] = a.hasPrefix("https://") ? a : nil
        d["ao3_url"] = p.hasPrefix("https://") ? p : nil
        if let data = try? JSONSerialization.data(withJSONObject: d, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: u, options: .atomic)
        }
    }

    /// AO3's New Work page, with the work text on the clipboard.
    func openAO3() {
        guard let p = publishDraft?.ao3 else { return }
        if let bad = p.problems.first(where: { $0.blocking }) { alert = bad.message; return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(p.body, forType: .string)
        if let u = URL(string: "https://archiveofourown.org/works/new") { NSWorkspace.shared.open(u) }
        showFlash("The work text is on the clipboard: paste it with AO3's editor set to HTML")
    }

    /// Booth ▸ Soundgasm Login…: saved only on this Mac (readable only by you), sent only to
    /// soundgasm.net; checked right away, and not kept if Soundgasm turns it down.
    func setSoundgasmLogin() {
        let a = NSAlert()
        a.messageText = "Soundgasm login"
        a.informativeText = "Booth uploads to Soundgasm as you. Your login is stored only on this Mac, readable only by you, and sent only to soundgasm.net."
        let user = NSTextField(frame: NSRect(x: 0, y: 32, width: 300, height: 24))
        user.placeholderString = "Username"
        let pass = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        pass.placeholderString = "Password"
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 300, height: 56))
        box.addSubview(user)
        box.addSubview(pass)
        a.accessoryView = box
        a.addButton(withTitle: "Save")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = user
        guard a.runModal() == .alertFirstButtonReturn else { return }
        let u = user.stringValue.trimmingCharacters(in: .whitespacesAndNewlines), p = pass.stringValue
        guard !u.isEmpty, !p.isEmpty,
              let data = try? JSONSerialization.data(withJSONObject: ["username": u, "password": p]) else { return }
        let url = root.appendingPathComponent(".soundgasm_login")
        try? FileManager.default.removeItem(at: url)
        guard FileManager.default.createFile(atPath: url.path, contents: data, attributes: [.posixPermissions: 0o600]) else {
            alert = "Couldn't save the login."
            return
        }
        job = JobProgress(title: "Checking your Soundgasm login")
        Task {
            let (code, _, err) = await runBooth(["publish", "--check"], capture: true)
            job = nil
            if code == 0 {
                showFlash("Logged in to Soundgasm as \(u)")
            } else if err.contains("username and password") {
                try? FileManager.default.removeItem(at: url)
                alert = "Soundgasm didn't accept that username and password, so Booth didn't keep them."
            } else {
                alert = "Login saved, but Booth couldn't check it:\n\(err.suffix(300))"
            }
            if showPublish, let n = project { await loadPublishDraft(n) }
        }
    }

    /// Uploaded, and Soundgasm is still processing it (it takes a few minutes to show up).
    var soundgasmPending: Bool { publishDraft.map { $0.uploaded != nil && $0.soundgasm_url == nil } ?? false }

    /// Look for this release on your Soundgasm profile and note its link (`booth publish NAME --find`).
    func findOnSoundgasm(quiet: Bool) async {
        guard let name = project, publishDraft?.logged_in_as != nil, !findingOnSoundgasm else { return }
        findingOnSoundgasm = true
        defer { findingOnSoundgasm = false }
        let (code, _, err) = await runBooth(["publish", name, "--find"], capture: true)
        await loadPublishDraft(name)
        if code == 0, let u = publishDraft?.soundgasm_url {
            showFlash("On Soundgasm: \(u)")
        } else if !quiet {
            alert = err.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    /// Upload the master; asks first, every time.
    func uploadToSoundgasm() {
        guard let name = project, let d = publishDraft, let who = d.logged_in_as else { return }
        let again = d.soundgasm_url != nil || d.uploaded != nil
        let a = NSAlert()
        a.messageText = again ? "Upload another copy to Soundgasm?" : "Upload to Soundgasm?"
        a.informativeText = "“\(d.rendered.title)” goes public on \(who)'s Soundgasm profile as soon as it's uploaded."
            + (d.soundgasm_url.map { "\n\nIt's already there: \($0)" }
               ?? d.uploaded.map { "\n\nYou uploaded it \($0), and Soundgasm may still be processing that one." } ?? "")
        a.addButton(withTitle: "Upload")
        a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        phase = .processing
        job = JobProgress(title: "Publishing to Soundgasm")
        Task {
            let (code, _, err) = await runBooth(["publish", name, "--soundgasm", "--yes"] + (again ? ["--again"] : []), capture: false)
            job = nil
            phase = .idle
            await loadPublishDraft(name)
            if code == 0, let u = publishDraft?.soundgasm_url {
                showFlash("On Soundgasm: \(u)")
            } else if code == 0 {
                showFlash("Uploaded. Soundgasm takes a few minutes to process it; Booth keeps checking while Publish is open")
            } else {
                let why = err.trimmingCharacters(in: .whitespacesAndNewlines)
                alert = (soundgasmPending ? "Soundgasm took the file, but something went wrong after:\n" : "The upload didn't go through.\n")
                    + why.suffix(400) + "\n\n(Details: build/publish/publish.log in the project.)"
            }
        }
    }

    func setWhysperLogin() {
        let a = NSAlert()
        a.messageText = "Whysper login"
        a.informativeText = "Booth uploads to Whysper as you, and saves each post there as a draft for you to publish. Your login is stored only on this Mac, readable only by you, and sent only to whysper.me."
        let email = NSTextField(frame: NSRect(x: 0, y: 32, width: 300, height: 24))
        email.placeholderString = "Email"
        let pass = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 24))
        pass.placeholderString = "Password"
        let box = NSView(frame: NSRect(x: 0, y: 0, width: 300, height: 56))
        box.addSubview(email)
        box.addSubview(pass)
        a.accessoryView = box
        a.addButton(withTitle: "Save")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = email
        guard a.runModal() == .alertFirstButtonReturn else { return }
        let e = email.stringValue.trimmingCharacters(in: .whitespacesAndNewlines), p = pass.stringValue
        guard !e.isEmpty, !p.isEmpty,
              let data = try? JSONSerialization.data(withJSONObject: ["email": e, "password": p]) else { return }
        let url = root.appendingPathComponent(".whysper_login")
        try? FileManager.default.removeItem(at: url)
        try? FileManager.default.removeItem(at: root.appendingPathComponent(".whysper_session"))
        guard FileManager.default.createFile(atPath: url.path, contents: data, attributes: [.posixPermissions: 0o600]) else {
            alert = "Couldn't save the login."
            return
        }
        Task { await checkWhysper(loginFile: url, code: nil) }
    }

    private func checkWhysper(loginFile: URL, code: String?) async {
        job = JobProgress(title: "Checking your Whysper login")
        let (status, out, err) = await runBooth(["publish", "--whysper-check"] + (code.map { ["--code", $0] } ?? []), capture: true)
        job = nil
        if status == 0 {
            let who = out.components(separatedBy: " as ").last?.components(separatedBy: ";").first ?? "you"
            showFlash("Signed in to Whysper as \(who)")
        } else if err.contains("two-factor code"), let c = askTwoFactorCode() {
            await checkWhysper(loginFile: loginFile, code: c)
            return
        } else if err.contains("didn't accept") {
            try? FileManager.default.removeItem(at: loginFile)
            alert = "Whysper didn't accept that email and password, so Booth didn't keep them."
        } else {
            alert = "Login saved, but Booth couldn't check it:\n\(err.suffix(300))"
        }
        if showPublish, let n = project { await loadPublishDraft(n) }
    }

    private func askTwoFactorCode() -> String? {
        let a = NSAlert()
        a.messageText = "Whysper two-factor code"
        a.informativeText = "Enter the code from your authenticator app. Booth keeps the session, so it asks again only when Whysper signs you out."
        let f = NSTextField(frame: NSRect(x: 0, y: 0, width: 200, height: 24))
        f.placeholderString = "123456"
        a.accessoryView = f
        a.addButton(withTitle: "Continue")
        a.addButton(withTitle: "Cancel")
        a.window.initialFirstResponder = f
        guard a.runModal() == .alertFirstButtonReturn else { return nil }
        let c = f.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        return c.isEmpty ? nil : c
    }

    /// Upload the AAC export to Whysper and save the post there as a draft, then open it.
    func uploadToWhysper(code: String? = nil) {
        guard let name = project, let d = publishDraft else { return }
        let again = d.whysper_url != nil
        if code == nil {
            let a = NSAlert()
            a.messageText = again ? "Make another draft on Whysper?" : "Upload to Whysper as a draft?"
            a.informativeText = "Booth uploads the audio and saves “\(d.whysper_title ?? d.rendered.title)” as a draft on your Whysper account. Nothing goes public until you publish it there, after checking its tags and visibility."
                + (d.whysper_url.map { "\n\nThere's already one: \($0)" } ?? "")
            a.addButton(withTitle: "Upload")
            a.addButton(withTitle: "Cancel")
            guard a.runModal() == .alertFirstButtonReturn else { return }
        }
        phase = .processing
        job = JobProgress(title: "Publishing to Whysper")
        Task {
            let args = ["publish", name, "--whysper-draft", "--yes", "--no-open"] + (again ? ["--again"] : [])
                + (code.map { ["--code", $0] } ?? [])
            let (status, _, err) = await runBooth(args, capture: false)
            job = nil
            phase = .idle
            await loadPublishDraft(name)
            if status == 0, let s = publishDraft?.whysper_url, let u = URL(string: s) {
                NSWorkspace.shared.open(u)
                showFlash("Saved as a draft on Whysper: publish it there")
            } else if err.contains("two-factor code"), let c = askTwoFactorCode() {
                uploadToWhysper(code: c)
            } else {
                alert = "It didn't go to Whysper.\n" + err.trimmingCharacters(in: .whitespacesAndNewlines).suffix(400)
                    + "\n\n(Details: build/publish/publish.log in the project.)"
            }
        }
    }

    /// Whysper has no public API: export the AAC file it plays as uploaded, show it in Finder, and
    /// open Whysper's upload page; the sheet's Copy buttons carry the post's fields over.
    func prepareWhysper() {
        guard let name = project else { return }
        phase = .processing
        job = JobProgress(title: "Preparing for Whysper")
        Task {
            let (code, _, err) = await runBooth(["publish", name, "--whysper", "--no-open"], capture: false)
            job = nil
            phase = .idle
            await loadPublishDraft(name)
            guard code == 0, let f = publishDraft?.whysper_file else {
                alert = "Couldn't export the audio for Whysper.\n\(err.suffix(400))"
                return
            }
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: f)])
            if let u = URL(string: "https://whysper.me/create/upload") { NSWorkspace.shared.open(u) }
            showFlash("Upload the file Finder shows, then make the post with the fields here")
        }
    }

    /// Reddit's submit page, title and link filled in; the body goes on the clipboard.
    func openReddit() {
        guard let d = publishDraft else { return }
        let problems = d.problems ?? []
        if d.reddit_urls.isEmpty {
            if let p = problems.first(where: { $0.blocking }) { alert = p.message }
            return
        }
        if !problems.isEmpty {
            let a = NSAlert()
            a.messageText = problems.contains(where: { $0.blocking }) ? "Some subreddits won't take this post" : "Post anyway?"
            a.informativeText = problems.map { ($0.blocking ? "Skipping: " : "") + $0.message }.joined(separator: "\n\n")
            a.addButton(withTitle: "Open Reddit")
            a.addButton(withTitle: "Cancel")
            guard a.runModal() == .alertFirstButtonReturn else { return }
        }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(d.rendered.body, forType: .string)
        for s in d.reddit_urls { if let u = URL(string: s) { NSWorkspace.shared.open(u) } }
        showFlash("The post's body is on the clipboard: paste it, pick flair, and click Post")
    }
}

struct PublishSheet: View {
    @EnvironmentObject var m: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var desc = ""
    @State private var redditTitle = ""
    @State private var postBody = ""
    @State private var subs = ""
    @State private var offer = ""
    @State private var wTitle = ""
    @State private var wTags = ""
    @State private var wBody = ""
    @State private var wURL = ""
    @State private var aTitle = ""
    @State private var aSummary = ""
    @State private var aTags = ""
    @State private var aBody = ""
    @State private var aAudio = ""
    @State private var aURL = ""
    @AppStorage("publishTab") private var tab = 0

    private var wTagList: [String] { list(wTags) }

    private func list(_ s: String) -> [String] {
        s.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.filter { !$0.isEmpty }
    }

    private var subList: [String] {
        subs.split(whereSeparator: { $0 == "," || $0 == " " }).map { String($0).replacingOccurrences(of: "r/", with: "") }.filter { !$0.isEmpty }
    }

    var body: some View {
        let d = m.publishDraft
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Publish").font(.title2.bold())
                Spacer()
                Picker("", selection: $tab) {
                    Text("Soundgasm").tag(0)
                    Text("Reddit").tag(1)
                    Text("Whysper").tag(2)
                    if d?.ao3 != nil { Text("AO3").tag(3) }
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 320)
            }
            if tab == 0 { GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("Soundgasm").font(.headline)
                        Spacer()
                        if let who = d?.logged_in_as { Text("as \(who)").foregroundStyle(.secondary) }
                        Button(d?.logged_in_as == nil ? "Set Login…" : "Change Login…") { m.setSoundgasmLogin() }
                    }
                    labeled("Title", count: title.count, max: 256) {
                        TextField("Title", text: $title, axis: .vertical).lineLimit(3...5)
                    }
                    labeled("Description") { editor($desc, height: 110) }
                    HStack {
                        if let s = d?.soundgasm_url, let u = URL(string: s) {
                            Link(s, destination: u).lineLimit(1).truncationMode(.middle)
                            Button("Copy Link") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(s, forType: .string)
                            }
                        } else if let when = d?.uploaded {
                            if m.findingOnSoundgasm { ProgressView().controlSize(.small) }
                            Text("Uploaded \(when). Soundgasm takes a few minutes to process it.")
                                .foregroundStyle(.secondary).lineLimit(2)
                            Button("Check Now") { Task { await m.findOnSoundgasm(quiet: false) } }
                                .disabled(m.findingOnSoundgasm)
                        } else {
                            Text(d?.logged_in_as == nil ? "Set your login to upload." : "Not uploaded yet.").foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button(d?.soundgasm_url == nil && d?.uploaded == nil ? "Upload to Soundgasm…" : "Upload Again…") {
                            save()
                            Task {
                                if let n = m.project { await m.loadPublishDraft(n) }
                                m.uploadToSoundgasm()
                            }
                        }
                        .disabled(m.isBusy || d?.logged_in_as == nil || title.isEmpty || title.count > 256)
                    }
                }
                .padding(6)
            } }
            if tab == 1 { GroupBox {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Reddit").font(.headline)
                    labeled("Subreddits") { TextField("e.g. SomeSub, AnotherSub", text: $subs) }
                    labeled("Script offer on Reddit", note: "the post links it instead of the script") {
                        HStack {
                            TextField("https://www.reddit.com/r/…/comments/…", text: $offer)
                            Button("Find on Reddit") {
                                if let s = d?.offer_search, let u = URL(string: s) { NSWorkspace.shared.open(u) }
                            }
                            .help("Opens Reddit's search for the writer's posts named like the script; copy the offer's link here")
                        }
                    }
                    labeled("Title", count: redditTitle.count, max: 300) {
                        TextField("Title", text: $redditTitle, axis: .vertical).lineLimit(4...6)
                    }
                    labeled("Body", note: postBody.contains("{soundgasm}") ? "{soundgasm} becomes your upload's link" : nil) { editor($postBody, height: 110) }
                    ForEach(d?.problems ?? [], id: \.self) { p in
                        Label(p.message, systemImage: p.blocking ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                            .foregroundStyle(p.blocking ? Color.red : Color.orange)
                            .font(.callout).fixedSize(horizontal: false, vertical: true)
                    }
                    HStack(alignment: .top) {
                        Text("Reddit fills in the title and the Soundgasm link. Booth copies the body for you to paste; pick flair, then Post.")
                            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        Button("Copy Body & Open Reddit") {
                            save()
                            Task {
                                if let n = m.project { await m.loadPublishDraft(n) }
                                m.openReddit()
                            }
                        }
                        .disabled(d?.soundgasm_url == nil || subList.isEmpty || redditTitle.count > 300)
                        .help(d?.soundgasm_url == nil ? "Upload to Soundgasm first: the post links to it" : "")
                    }
                }
                .padding(6)
            } }
            if tab == 2 { GroupBox { whysperBox(d).padding(6) } }
            if tab == 3, let p = d?.ao3 { GroupBox { ao3Box(p).padding(6) } }
            if let job = m.job {
                ProgressView(value: job.frac) {
                    Text(job.stage.isEmpty ? job.title : job.stage) + Text(job.detail.isEmpty ? "" : " · \(job.detail)").foregroundColor(.secondary)
                }
            }
            HStack {
                Spacer()
                Button("Done") { save(); dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 660)
        .onAppear { load() }
        .task(id: m.publishDraft?.uploaded) {
            // while Soundgasm processes an upload, look for it every half minute (for up to 20)
            for _ in 0..<40 where m.soundgasmPending {
                await m.findOnSoundgasm(quiet: true)
                if !m.soundgasmPending { break }
                do { try await Task.sleep(nanoseconds: 30_000_000_000) } catch { break }
            }
        }
        .onChange(of: m.publishDraft?.rendered) { _, r in
            // after a save or an upload: the body carries the links, the title the subreddits' fixes
            if let r { postBody = r.body; redditTitle = r.reddit_title; if let w = r.whysper_body { wBody = w } }
        }
        .onChange(of: m.publishDraft?.ao3) { _, _ in loadAO3() }
        .onChange(of: m.publishDraft?.whysper_url) { _, u in
            // after a draft upload: keep its link, so Done doesn't save the empty field over it
            if let u { wURL = u }
        }
    }

    private func load() {
        guard let d = m.publishDraft else { return }
        title = d.rendered.title
        desc = d.rendered.description
        redditTitle = d.rendered.reddit_title
        postBody = d.rendered.body
        subs = d.subreddits.joined(separator: ", ")
        offer = d.script_offer ?? ""
        wTitle = d.whysper_title ?? ""
        wTags = (d.whysper_tags ?? []).joined(separator: ", ")
        wBody = d.rendered.whysper_body ?? ""
        wURL = d.whysper_url ?? ""
        loadAO3()
        if d.ao3 == nil && tab == 3 { tab = 0 }
    }

    private func loadAO3() {
        guard let p = m.publishDraft?.ao3 else { return }
        aTitle = p.title
        aSummary = p.summary
        aTags = p.tags.joined(separator: ", ")
        aBody = p.body
        aAudio = p.audio
        aURL = p.url ?? ""
    }

    /// Save, then lay the post out again (the audio's link goes into the text and tags).
    private func refreshAO3(then done: @escaping () -> Void = {}) {
        save()
        Task {
            if let n = m.project { await m.loadPublishDraft(n) }
            done()
        }
    }

    private func save() {
        m.savePublish(title: title, description: desc, redditTitle: redditTitle, body: postBody, subreddits: subList,
                      scriptOffer: offer, whysperTitle: wTitle, whysperTags: wTagList, whysperBody: wBody, whysperURL: wURL)
        m.saveAO3(title: aTitle, summary: aSummary, tags: list(aTags), body: aBody, audio: aAudio, url: aURL)
    }

    @ViewBuilder private func ao3Box(_ p: PublishDraft.AO3Post) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Archive of Our Own").font(.headline)
            labeled("Audio file's link", note: "on your own host: AO3 doesn't host audio") {
                HStack {
                    TextField("https://…/podfic.mp3", text: $aAudio).onSubmit { refreshAO3() }
                    Button("Use Link") { refreshAO3() }.disabled(aAudio == p.audio)
                }
            }
            labeled("Title", count: aTitle.count, max: 255) {
                HStack { TextField("[Podfic] Title", text: $aTitle); copyButton(aTitle) }
            }
            labeled("From the fic", note: "copy each into its field") {
                VStack(alignment: .leading, spacing: 3) {
                    fact("Rating", p.rating ?? "")
                    fact("Warnings", p.warnings.joined(separator: ", "))
                    fact("Fandoms", p.fandoms.joined(separator: ", "))
                    fact("Categories", p.categories.joined(separator: ", "))
                    fact("Relationships", p.relationships.joined(separator: ", "))
                    fact("Characters", p.characters.joined(separator: ", "))
                    fact("Inspired by", p.inspired_by ?? "")
                }
            }
            labeled("Additional tags") {
                HStack(alignment: .top) {
                    TextField("Podfic, …", text: $aTags, axis: .vertical).lineLimit(2...4)
                    copyButton(aTags)
                }
            }
            labeled("Summary", count: aSummary.count, max: 1250) {
                HStack(alignment: .top) { editor($aSummary, height: 60); copyButton(aSummary) }
            }
            labeled("Work text", note: "HTML") {
                HStack(alignment: .top) { editor($aBody, height: 90); copyButton(aBody) }
            }
            ForEach(p.problems, id: \.self) { x in
                Label(x.message, systemImage: x.blocking ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                    .foregroundStyle(x.blocking ? Color.red : Color.orange)
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack(alignment: .top) {
                TextField("Your AO3 post's link, once it's up", text: $aURL)
                Button("Copy Text & Open AO3") { refreshAO3 { m.openAO3() } }
            }
        }
    }

    @ViewBuilder private func fact(_ label: String, _ value: String) -> some View {
        if !value.isEmpty {
            HStack {
                Text(label).foregroundStyle(.secondary).frame(width: 90, alignment: .leading)
                Text(value).lineLimit(1).truncationMode(.tail).textSelection(.enabled).help(value)
                Spacer()
                copyButton(value)
            }
        }
    }

    @ViewBuilder private func whysperBox(_ d: PublishDraft?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Whysper").font(.headline)
                Spacer()
                Button(d?.whysper_login == true ? "Change Login…" : "Set Login…") { m.setWhysperLogin() }
            }
            labeled("Title", count: wTitle.count, max: 100) {
                HStack(alignment: .top) {
                    TextField("Title, without tags", text: $wTitle, axis: .vertical).lineLimit(1...3)
                    copyButton(wTitle)
                }
            }
            labeled("Tags", note: "\(wTagList.count) tags, for Whysper's tag box"
                    + (wTagList.contains { $0.hasPrefix("Script:@") } ? " · check the writer's Whysper name in Script:@" : "")) {
                HStack(alignment: .top) {
                    TextField("F4A, NSFW, Audio, …", text: $wTags, axis: .vertical).lineLimit(3...6)
                    copyButton(wTagList.joined(separator: ", "))
                }
            }
            labeled("Body", count: wBody.count, max: 25_000) {
                HStack(alignment: .top) {
                    editor($wBody, height: 110)
                    copyButton(wBody)
                }
            }
            if let s = d?.soundgasm_url {
                labeled("Also posted on") {
                    HStack { Text(s).lineLimit(1).truncationMode(.middle).textSelection(.enabled); Spacer(); copyButton(s) }
                }
            }
            ForEach(d?.whysper_problems ?? [], id: \.self) { p in
                Label(p.message, systemImage: p.blocking ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                    .foregroundStyle(p.blocking ? Color.red : Color.orange)
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            HStack(alignment: .top) {
                Text(d?.whysper_login == true
                     ? "Booth uploads the audio as AAC, which Whysper plays as uploaded, and saves the post as a draft. Check its tags and visibility there, then publish it."
                     : "Set your login to upload from Booth, or export the audio and make the post yourself with these fields.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Spacer()
                VStack(alignment: .trailing) {
                    Button(d?.whysper_url == nil ? "Upload as Draft…" : "Upload Again…") {
                        save()
                        Task {
                            if let n = m.project { await m.loadPublishDraft(n) }
                            m.uploadToWhysper()
                        }
                    }
                    .disabled(m.isBusy || d?.whysper_login != true || wTitle.isEmpty || wTitle.count > 100
                              || (d?.whysper_problems ?? []).contains { $0.blocking })
                    Button("Export Audio Only") {
                        save()
                        m.prepareWhysper()
                    }
                    .disabled(m.isBusy)
                }
            }
            if let sc = d?.whysper_script, let u = URL(string: sc) {
                labeled("Script on Whysper", note: "the draft links it") {
                    Link(sc, destination: u).lineLimit(1).truncationMode(.middle)
                }
            }
            labeled("Your Whysper post", note: "Booth fills this in for a draft it uploads") {
                HStack {
                    TextField("https://whysper.me/p/…", text: $wURL)
                    if let u = URL(string: wURL), wURL.hasPrefix("https://whysper.me/") { Link("Open", destination: u) }
                }
            }
        }
    }

    private func copyButton(_ text: String) -> some View {
        Button {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
            m.showFlash("Copied")
        } label: { Image(systemName: "doc.on.doc") }
        .help("Copy")
        .disabled(text.isEmpty)
    }

    private func labeled<C: View>(_ label: String, count: Int? = nil, max: Int? = nil, note: String? = nil,
                                  @ViewBuilder _ content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(label).foregroundStyle(.secondary)
                Spacer()
                if let note { Text(note).font(.caption).foregroundStyle(.secondary) }
                if let count {
                    Text(max.map { "\(count) / \($0)" } ?? "\(count) characters")
                        .font(.caption).monospacedDigit()
                        .foregroundStyle(max.map { count > $0 } == true ? Color.red : Color.secondary)
                }
            }
            content()
        }
    }

    private func editor(_ text: Binding<String>, height: CGFloat) -> some View {
        TextEditor(text: text)
            .font(.body)
            .frame(height: height)
            .scrollContentBackground(.hidden)
            .padding(4)
            .background(Color(nsColor: .textBackgroundColor))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color(nsColor: .separatorColor)))
    }
}
