import Foundation
import Darwin

/// Local whisper-server (whisper.cpp, from the Nix runtime) kept warm for live follow.
/// Audio never leaves the machine.
final class WhisperServer {
    let root: URL
    let model: String
    private(set) var port: Int = 0
    private var proc: Process?

    init(root: URL, model: String = "base.en") { self.root = root; self.model = model }

    var isRunning: Bool { proc?.isRunning ?? false }

    func start() throws {
        if isRunning { return }
        let modelFile = root.appendingPathComponent("models/ggml-\(model).bin")
        guard FileManager.default.fileExists(atPath: modelFile.path) else {
            throw NSError(domain: "Booth", code: 1, userInfo: [NSLocalizedDescriptionKey:
                "The whisper model isn't downloaded yet. Run `./booth models` in the voice-booth folder (once, about 640 MB)."])
        }
        port = WhisperServer.freePort()
        let p = Process()
        p.executableURL = root.appendingPathComponent("result/bin/whisper-server")
        p.arguments = ["-m", root.appendingPathComponent("models/ggml-\(model).bin").path,
                       "--port", "\(port)", "--host", "127.0.0.1", "-t", "4", "-sns",
                       // DTW word timing (needs flash attention off): far steadier than token timestamps
                       "--dtw", model, "-nfa"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try p.run()
        proc = p
    }

    func stop() { proc?.terminate(); proc = nil }

    struct Result { let text: String; let words: [ASRWord] }

    /// Transcribe a WAV; word times come back offset by `offset` (the window's session time).
    func transcribe(wav: Data, offset: Double = 0) async -> Result? {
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
