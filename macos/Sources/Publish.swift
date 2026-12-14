import AppKit
import SwiftUI

/// `booth publish NAME --json`: the release's draft (see src/booth/publish.py).
struct PublishDraft: Decodable, Equatable {
    struct Rendered: Decodable, Equatable {
        var title: String
        var description: String
        var reddit_title: String
        var body: String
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
                     scriptOffer: String) {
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
        if let data = try? JSONSerialization.data(withJSONObject: d, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: u, options: .atomic)
        }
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

    private var subList: [String] {
        subs.split(whereSeparator: { $0 == "," || $0 == " " }).map { String($0).replacingOccurrences(of: "r/", with: "") }.filter { !$0.isEmpty }
    }

    var body: some View {
        let d = m.publishDraft
        VStack(alignment: .leading, spacing: 14) {
            Text("Publish").font(.title2.bold())
            GroupBox {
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
            }
            GroupBox {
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
            }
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
            if let r { postBody = r.body; redditTitle = r.reddit_title }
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
    }

    private func save() {
        m.savePublish(title: title, description: desc, redditTitle: redditTitle, body: postBody, subreddits: subList,
                      scriptOffer: offer)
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
