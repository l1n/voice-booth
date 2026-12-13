import Foundation
import Darwin

/// Local whisper-server (whisper.cpp, from the Nix runtime) kept warm for live follow.
/// Audio never leaves the machine.
final class WhisperServer {
    let paths: BoothPaths
    let model: String
    private(set) var port: Int = 0
    private var proc: Process?
    private var startedAt = Date.distantPast
    /// Times the server died mid-session and was brought back.
    private(set) var restarts = 0

    init(model: String = "base.en", paths: BoothPaths = .current) { self.paths = paths; self.model = model }

    var isRunning: Bool { proc?.isRunning ?? false }

    func start() throws {
        if isRunning { return }
        let modelFile = paths.model(model)
        guard FileManager.default.fileExists(atPath: modelFile.path) else {
            throw NSError(domain: "Booth", code: 1, userInfo: [NSLocalizedDescriptionKey:
                "The speech model isn't downloaded yet (File ▸ Download Speech Models…, about 640 MB, once)."])
        }
        port = WhisperServer.freePort()
        let p = Process()
        p.executableURL = paths.bin.appendingPathComponent("whisper-server")
        p.arguments = ["-m", modelFile.path,
                       "--port", "\(port)", "--host", "127.0.0.1",
                       "-t", "\(min(4, ProcessInfo.processInfo.activeProcessorCount))", "-sns",   // never more than the cores
                       // DTW word timing (needs flash attention off): far steadier than token timestamps
                       "--dtw", model, "-nfa"]
            + (ProcessInfo.processInfo.environment["BOOTH_NO_GPU"] == "1" ? ["-ng"] : [])   // CI: CPU only
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        p.environment = ProcessInfo.processInfo.environment.merging(paths.env) { $1 }
        try p.run()
        proc = p
        startedAt = Date()
    }

    func stop() { proc?.terminate(); proc = nil }

    struct Result { let text: String; let words: [ASRWord] }

    /// Transcribe a WAV; word times come back offset by `offset` (the window's session time).
    func transcribe(wav: Data, offset: Double = 0) async -> Result? {
        if proc != nil && !isRunning {
            // it died (whisper.cpp aborts on the odd input): bring it back rather than leave live
            // follow frozen for the rest of the session; this window is lost while the model loads
            if Date().timeIntervalSince(startedAt) > 2 { restarts += 1; try? start() }
            return nil
        }
        guard isRunning, port > 0 else { return nil }
        let boundary = UUID().uuidString
        var body = Data()
        func add(_ s: String) { body.append(s.data(using: .utf8)!) }
        add("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n")
        body.append(wav)
        add("\r\n--\(boundary)\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\nverbose_json\r\n")
        add("--\(boundary)\r\nContent-Disposition: form-data; name=\"temperature\"\r\n\r\n0.0\r\n--\(boundary)--\r\n")
        var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/inference")!)
        req.httpMethod = "POST"
        req.timeoutInterval = 10
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        let text = (obj["text"] as? String ?? "").split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        return Result(text: text, words: parseWhisperWords(obj, offset: offset))
    }

    static func freePort() -> Int {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return 8915 }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let ok = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, len) == 0 && getsockname(fd, $0, &len) == 0
            }
        }
        return ok ? Int(UInt16(bigEndian: addr.sin_port)) : 8915
    }
}
