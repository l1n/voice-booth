import Foundation

/// Mirrors `booth export-script` JSON (the Python parser is the single source of truth).
struct InlineCue: Codable {
    let at_word: Int
    let cues: [String]?
    let nonverbals: [String]?
    let scene: String?
    let gap: Bool?
}

struct ScriptItem: Codable, Identifiable {
    let id: Int
    let kind: String          // "say" | "gap" | "sfx"
    let text: String?
    let tones: [String]?
    let cues: [String]?
    let nonverbals: [String]?
    let scene: String?
    let inline: [InlineCue]?
    let w0: Int?
    let w1: Int?
    let raw: String?
    let prose: Bool?          // a fic's line: (…) and […] are read out
}

struct ScriptDoc: Codable {
    let items: [ScriptItem]
    let words: [String]
}
