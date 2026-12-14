import SwiftUI

struct BoothApp: App {
    @StateObject private var model = AppModel()
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        WindowGroup("Booth") {
            ContentView()
                .environmentObject(model)
                .frame(minWidth: 960, minHeight: 620)
                .onAppear { delegate.model = model; model.ensureModels() }
                .alert("Booth", isPresented: Binding(get: { model.alert != nil },
                                                     set: { if !$0 { model.alert = nil } })) {
                    Button("OK") {}
                } message: { Text(model.alert ?? "") }
        }
        .commands { FileCommands(model: model) }
    }
}

/// The File menu, laid out like Audacity's: New / Open / Open Recent / Close, Save Project /
/// Save Project As… / Back Up Project…, Export ▸, Import ▸.
struct FileCommands: Commands {
    @ObservedObject var model: AppModel
    var body: some Commands {
        CommandGroup(after: .appSettings) {
            Button("Freesound API Key…") { model.setFreesoundKey() }
            Button("Soundgasm Login…") { model.setSoundgasmLogin() }
            Button("Whysper Login…") { model.setWhysperLogin() }
        }
        CommandGroup(replacing: .newItem) {
            Button("New Project from Script…") { model.showImport = true }
                .keyboardShortcut("n").disabled(model.isBusy)
            Button("Open Project…") { model.openProject() }
                .keyboardShortcut("o").disabled(model.isBusy)
            Menu("Open Recent") {
                ForEach(model.recentProjects, id: \.self) { p in Button(model.displayName(p)) { model.open(p) } }
                Divider()
                Button("Clear Menu") { model.clearRecents() }.disabled(model.recentProjects.isEmpty)
            }
            .disabled(model.isBusy)
        }
        CommandGroup(replacing: .saveItem) {
            Button("Close") { NSApp.keyWindow?.performClose(nil) }.keyboardShortcut("w")
            Divider()
            Button("Save Project") { model.saveProject() }
                .keyboardShortcut("s").disabled(model.project == nil)
            Button("Save Project As…") { model.saveProjectAs(backup: false) }
                .keyboardShortcut("s", modifiers: [.command, .shift]).disabled(model.project == nil || model.isBusy)
            Button("Back Up Project…") { model.saveProjectAs(backup: true) }
                .disabled(model.project == nil || model.isBusy)
            Divider()
            Menu("Export") {
                Button("Export as MP3…") { model.exportMaster(preset: "mp3") }
                Button("Export as WAV…") { model.exportMaster(preset: "wav") }
                Button("Export as M4A…") { model.exportMaster(preset: "m4a") }
                Button("Export as FLAC…") { model.exportMaster(preset: "flac") }
                Divider()
                Button("Export Audio…") { model.exportMaster() }.keyboardShortcut("e", modifiers: [.command, .shift])
                Button("Export Selected Audio…") { model.exportSelection() }
            }
            .disabled(model.isBusy || !model.hasMix)
            Button("Publish…") { model.openPublish() }
                .keyboardShortcut("p", modifiers: [.command, .shift]).disabled(model.isBusy || !model.hasMix)
            Menu("Import") {
                Button("Script…") { model.showImport = true }
                Button("Audio…") { model.importAudio() }.keyboardShortcut("i", modifiers: [.command, .shift])
                    .disabled(model.project == nil)
            }
            .disabled(model.isBusy)
            Divider()
            Button("Download Speech Models…") { model.ensureModels(userAsked: true) }.disabled(model.isBusy)
            Button("Show Project in Finder") { model.revealProject() }
                .keyboardShortcut("r", modifiers: [.command, .shift]).disabled(model.project == nil)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { model?.shutdown() }   // finalize any open recording, stop whisper-server
    }
}

@main
enum Main {
    static func main() {
        let args = CommandLine.arguments
        if args.contains("--selftest") {
            exit(SelfTest.run() ? 0 : 1)
        }
        if let i = args.firstIndex(of: "--dock-icon"), i + 1 < args.count {
            // write the recording-state Dock icon to a PNG (for checking how it looks)
            let base = NSImage(contentsOf: Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/AppIcon.icns"))
            guard let b = base, let tiff = DockIcon.recordingImage(base: b).tiffRepresentation,
                  let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) else { exit(1) }
            try? png.write(to: URL(fileURLWithPath: args[i + 1]))
            exit(0)
        }
        if args.contains("--replay") {
            exit(Replay.run(args: args) ? 0 : 1)
        }
        if let i = args.firstIndex(of: "--snapshot-editor"), i + 1 < args.count {
            let proj = i + 2 < args.count ? args[i + 2] : nil
            let ok = MainActor.assumeIsolated { Snapshot.runEditor(path: args[i + 1], project: proj) }
            exit(ok ? 0 : 1)
        }
        if let i = args.firstIndex(of: "--snapshot-publish"), i + 2 < args.count {
            let ok = MainActor.assumeIsolated { Snapshot.runPublish(path: args[i + 1], project: args[i + 2]) }
            exit(ok ? 0 : 1)
        }
        if let i = args.firstIndex(of: "--snapshot"), i + 1 < args.count {
            let ok = MainActor.assumeIsolated { Snapshot.run(path: args[i + 1]) }
            exit(ok ? 0 : 1)
        }
        BoothApp.main()
    }
}
