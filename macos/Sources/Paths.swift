import Foundation

/// Where Booth's pieces are. Two layouts:
/// - a source checkout (Booth.app built by macos/build.sh next to the repo): the `booth` launcher,
///   Nix runtime (result/), models and your projects all live in the repo;
/// - the standalone app (macos/package.sh): the launcher and runtime are inside the bundle, your
///   projects and profiles in ~/Documents/Booth, the models in ~/Library/Application Support/Booth.
///   It runs in the App Sandbox, where those are inside its container
///   (~/Library/Containers/local.voicebooth.Booth/Data/...) and it and every tool it starts can
///   reach nothing else of yours except files you pick in an Open or Save panel.
struct BoothPaths {
    let data: URL       // projects/, profiles/, .freesound_key, sfxroles.local.json
    let code: URL       // the `booth` launcher (and tests/ for the selftest)
    let bin: URL        // whisper-server, ffmpeg, python3
    let models: URL
    let bundled: Bool
    var scratch = false // data is a throwaway folder (-dataPath @tmp, for tests)

    /// Running under the App Sandbox (the standalone app is signed with it).
    static let sandboxed = ProcessInfo.processInfo.environment["APP_SANDBOX_CONTAINER_ID"] != nil

    static let current: BoothPaths = {
        let fm = FileManager.default
        let defaults = UserDefaults.standard
        if let res = Bundle.main.resourceURL, fm.fileExists(atPath: res.appendingPathComponent("app/booth").path) {
            let asked = defaults.string(forKey: "dataPath")
            let scratch = asked == "@tmp"
            let data = scratch ? fm.temporaryDirectory.appendingPathComponent("booth-scratch-\(getpid())")
                : asked.map { URL(fileURLWithPath: $0) } ?? fm.homeDirectoryForCurrentUser.appendingPathComponent("Documents/Booth")
            let models = defaults.string(forKey: "modelsPath").map { URL(fileURLWithPath: $0) }
                ?? fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Booth/models")
            for d in [data.appendingPathComponent("projects"), data.appendingPathComponent("profiles"), models] {
                try? fm.createDirectory(at: d, withIntermediateDirectories: true)
            }
            return BoothPaths(data: data, code: res.appendingPathComponent("app"),
                              bin: res.appendingPathComponent("runtime/bin"), models: models, bundled: true,
                              scratch: scratch)
        }
        let root = AppModel.findRoot()
        return BoothPaths(data: root, code: root, bin: root.appendingPathComponent("result/bin"),
                          models: root.appendingPathComponent("models"), bundled: false)
    }()

    /// Environment for `booth` runs, so the Python side agrees on the layout. TMPDIR: in the
    /// sandbox the only writable temp folder is the container's (which NSTemporaryDirectory knows).
    var env: [String: String] {
        var e = ["TMPDIR": NSTemporaryDirectory()]
        if bundled { e["BOOTH_HOME"] = data.path; e["BOOTH_MODELS"] = models.path }
        return e
    }

    var projects: URL { data.appendingPathComponent("projects") }

    /// A scratch folder in the library for handing files across the sandbox boundary: the app can
    /// read and write what you pick in a panel, its tools (Python, ffmpeg) only the library.
    func staging(_ kind: String) -> URL {
        let d = data.appendingPathComponent(".\(kind)", isDirectory: true)
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    var launcher: URL { code.appendingPathComponent("booth") }

    func model(_ name: String) -> URL { models.appendingPathComponent("ggml-\(name).bin") }
    static let requiredModels = ["base.en", "small.en", "silero-v5.1.2"]
    var missingModels: [String] { BoothPaths.requiredModels.filter { !FileManager.default.fileExists(atPath: model($0).path) } }
}
