import Foundation

/// Same normalization as booth.script.norm_word.
func normWord<S: StringProtocol>(_ w: S) -> String {
    let s = w.lowercased()
        .replacingOccurrences(of: "\u{2019}", with: "'")
        .replacingOccurrences(of: "\u{2026}", with: "...")
        .replacingOccurrences(of: "*", with: "")
    var scalars = String.UnicodeScalarView()
    for u in s.unicodeScalars where CharacterSet.alphanumerics.contains(u) || u == "'" || u == "_" {
        scalars.append(u)
    }
    var out = String(scalars)
    while out.hasPrefix("'") { out.removeFirst() }
    while out.hasSuffix("'") { out.removeLast() }
    return out
}

/// rapidfuzz `fuzz.ratio`: normalized Indel similarity = 2*LCS / (|a|+|b|) * 100.
func fuzzRatio(_ a: [UInt8], _ b: [UInt8]) -> Double {
    if a.isEmpty && b.isEmpty { return 100 }
    if a.isEmpty || b.isEmpty { return 0 }
    var prev = [Int](repeating: 0, count: b.count + 1)
    var cur = prev
    for i in 1...a.count {
        let ai = a[i - 1]
        for j in 1...b.count {
            cur[j] = ai == b[j - 1] ? prev[j - 1] + 1 : max(prev[j], cur[j - 1])
        }
        swap(&prev, &cur)
    }
    return 200.0 * Double(prev[b.count]) / Double(a.count + b.count)
}
