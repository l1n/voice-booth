import AVFoundation

/// Mic capture: any input format -> 48 kHz mono, written to a CAF file on a serial queue.
/// Keeps the last 8 s at 16 kHz Int16 for live ASR, reports levels, flags clap-like hits.
final class Recorder {
    static let sampleRate = 48000.0
    let outFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: Recorder.sampleRate,
                                  channels: 1, interleaved: false)!
    let asrFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000,
                                  channels: 1, interleaved: true)!
    private let engine = AVAudioEngine()
    private var file: AVAudioFile?
    private var toOut: AVAudioConverter?
    private var toAsr: AVAudioConverter?
    private var inFormat: AVAudioFormat?
    private let writeQ = DispatchQueue(label: "booth.writer")
    private let lock = NSLock()
    private var ring: [Int16] = []
    private let ringMax = 16000 * 8
    private var frames: Int64 = 0
    private var recentRMS: [Float] = []
    private var total16k: Int64 = 0
    // live clap detection: claps must beat the performer's own speech peaks and have body
    private var lpState: Float = 0
    private var voicedPeaks: [Float] = []        // peak dB of voiced buffers, last ~2 min
    private var lastClap: Double = -10
    /// (peak over speech dB, treble-vs-body dB) of the last buffer, for tuning/replay.
    private(set) var lastClapFeatures: (over: Float, bright: Float) = (0, 0)
    /// Peak envelope of the current session (new instance per session).
    private(set) var envelope = Envelope(sampleRate: Recorder.sampleRate)

    /// (rmsDB, peakDB) per buffer, called on the audio thread.
    var onLevel: ((Float, Float) -> Void)?
    /// Called on the audio thread when a sharp, loud transient (likely a clap) is seen.
    var onClap: (() -> Void)?

    var elapsed: Double { lock.lock(); defer { lock.unlock() }; return Double(frames) / Recorder.sampleRate }

    /// Set up converters + output file for a given input format (also used by the self-test).
    func prepare(url: URL, inputFormat: AVAudioFormat) throws {
        inFormat = inputFormat
        toOut = AVAudioConverter(from: inputFormat, to: outFormat)
        toOut?.downmix = true
        toAsr = AVAudioConverter(from: outFormat, to: asrFormat)
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: Recorder.sampleRate,
            AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 24,
            AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
        ]
        file = try AVAudioFile(forWriting: url, settings: settings,
                               commonFormat: .pcmFormatFloat32, interleaved: false)
        envelope = Envelope(sampleRate: Recorder.sampleRate)
        lock.lock(); frames = 0; total16k = 0; ring.removeAll(); recentRMS.removeAll()
        voicedPeaks.removeAll(); lpState = 0; lastClap = -10; lock.unlock()
    }

    func startEngine(url: URL) throws {
        let input = engine.inputNode
        let fmt = input.outputFormat(forBus: 0)
        guard fmt.sampleRate > 0, fmt.channelCount > 0 else {
            throw NSError(domain: "Booth", code: 1, userInfo: [NSLocalizedDescriptionKey: "No audio input device"])
        }
        try prepare(url: url, inputFormat: fmt)
        input.installTap(onBus: 0, bufferSize: 4800, format: fmt) { [weak self] buf, _ in
            self?.process(buf)
        }
        engine.prepare()
        try engine.start()
    }

    func stop() {
        if engine.isRunning {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
        }
        finish()
    }

    /// Drain the resampler's tail, then flush and close the file (CAF header finalized here).
    func finish() {
        if let conv = toOut, let f = inFormat, f != outFormat,
           let out = AVAudioPCMBuffer(pcmFormat: outFormat, frameCapacity: 8192) {
            var err: NSError?
            let st = conv.convert(to: out, error: &err) { _, s in s.pointee = .endOfStream; return nil }
            if st != .error, out.frameLength > 0 {
                lock.lock(); frames += Int64(out.frameLength); lock.unlock()
                writeQ.async { [weak self] in try? self?.file?.write(from: out) }
            }
        }
        writeQ.sync { self.file = nil }
    }

    private func convert(_ buf: AVAudioPCMBuffer, with conv: AVAudioConverter, to fmt: AVAudioFormat) -> AVAudioPCMBuffer? {
        let ratio = fmt.sampleRate / buf.format.sampleRate
        let cap = AVAudioFrameCount(Double(buf.frameLength) * ratio + 64)
        guard let out = AVAudioPCMBuffer(pcmFormat: fmt, frameCapacity: cap) else { return nil }
        var fed = false
        var err: NSError?
        let status = conv.convert(to: out, error: &err) { _, st in
            if fed { st.pointee = .noDataNow; return nil }
            fed = true
            st.pointee = .haveData
            return buf
        }
        return (status == .error || out.frameLength == 0) ? nil : out
    }

    func process(_ buf: AVAudioPCMBuffer) {
        let mono: AVAudioPCMBuffer
        if let f = inFormat, f == outFormat {
            mono = buf
        } else {
            guard let conv = toOut, let o = convert(buf, with: conv, to: outFormat) else { return }
            mono = o
        }
        let n = Int(mono.frameLength)
        guard n > 0, let ch = mono.floatChannelData?[0] else { return }

        // levels + live clap flag (the build re-detects claps properly)
        var sum: Float = 0, peak: Float = 0, lpPk: Float = 0, hpPk: Float = 0
        var y = lpState
        let a: Float = 1 - expf(-2 * .pi * 900 / Float(Recorder.sampleRate))   // one-pole ~900 Hz
        for i in 0..<n {
            let v = ch[i]
            sum += v * v; peak = max(peak, abs(v))
            y += a * (v - y)
            lpPk = max(lpPk, abs(y)); hpPk = max(hpPk, abs(v - y))
        }
        lpState = y
        let rmsDB = 10 * log10(sum / Float(n) + 1e-12)
        let peakDB = 20 * log10(peak + 1e-9)
        let bright = 20 * log10((hpPk + 1e-9) / (lpPk + 1e-9))
        lock.lock()
        frames += Int64(n)
        let now = Double(frames) / Recorder.sampleRate
        let history = recentRMS
        recentRMS.append(rmsDB)
        if recentRMS.count > 6 { recentRMS.removeFirst() }
        // speech peak reference: 97th percentile of voiced-buffer peaks
        let ref: Float = voicedPeaks.count >= 50 ? voicedPeaks.sorted()[Int(Float(voicedPeaks.count - 1) * 0.97)] : -14
        let over = peakDB - ref
        if rmsDB > -55 && over < 6 {
            voicedPeaks.append(peakDB)
            if voicedPeaks.count > 1200 { voicedPeaks.removeFirst(voicedPeaks.count - 1200) }
        }
        lastClapFeatures = (over, bright)
        var clap = false
        if history.count >= 4 {
            let quiet = history.sorted()[history.count / 2]
            // louder than nearly all of your speech, sudden, and clap-coloured: real treble
            // (speech bursts/plosives read below ~0) but not all treble (clicks read 17+)
            clap = over >= 6 && peakDB - quiet > 18 && bright >= 3 && bright <= 15 && now - lastClap > 0.35
            if clap { lastClap = now }
        }
        lock.unlock()
        envelope.push(ch, count: n)
        onLevel?(rmsDB, peakDB)
        if clap { onClap?() }

        // write (AVAudioFile is not thread-safe; keep all writes on one queue)
        writeQ.async { [weak self] in try? self?.file?.write(from: mono) }

        // 16 kHz ring for live follow
        if let conv = toAsr, let a = convert(mono, with: conv, to: asrFormat), let p = a.int16ChannelData?[0] {
            let m = Int(a.frameLength)
            lock.lock()
            ring.append(contentsOf: UnsafeBufferPointer(start: p, count: m))
            total16k += Int64(m)
            if ring.count > ringMax { ring.removeFirst(ring.count - ringMax) }
            lock.unlock()
        }
    }

    /// Last `seconds` of audio as a 16 kHz mono WAV for whisper-server, plus the session time it starts at.
    func recentWAV(seconds: Double = 8) -> (wav: Data, start: Double)? {
        lock.lock()
        let take = min(ring.count, Int(seconds * 16000))
        let samples = Array(ring.suffix(take))
        let start = Double(total16k - Int64(take)) / 16000
        lock.unlock()
        guard samples.count > 16000 else { return nil }
        return (wavData(samples, rate: 16000), start)
    }
}

func wavData(_ s: [Int16], rate: Int) -> Data {
    var d = Data()
    func u32(_ v: UInt32) { var x = v.littleEndian; d.append(Data(bytes: &x, count: 4)) }
    func u16(_ v: UInt16) { var x = v.littleEndian; d.append(Data(bytes: &x, count: 2)) }
    let bytes = UInt32(s.count * 2)
    d.append("RIFF".data(using: .ascii)!); u32(36 + bytes); d.append("WAVE".data(using: .ascii)!)
    d.append("fmt ".data(using: .ascii)!); u32(16); u16(1); u16(1); u32(UInt32(rate)); u32(UInt32(rate * 2)); u16(2); u16(16)
    d.append("data".data(using: .ascii)!); u32(bytes)
    s.withUnsafeBufferPointer { d.append(Data(buffer: $0)) }
    return d
}
