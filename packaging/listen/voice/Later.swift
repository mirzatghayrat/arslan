// The second ear's part of the rules: which sound of his sentence is kept for it, and which text becomes his message. It knows
// neither the microphone nor the ear, so its checks run it without them (tests/server/voice).
import Foundation

/// The sound of the open request, 16 kHz mono, in memory only. Its owner keeps it under a lock.
struct Kept {
    /// Until his first word is recognised, only so many seconds are kept: a request may be silent for a long time before he
    /// speaks. The recogniser names a word up to 2.5 s after it was said.
    static let before = 8
    /// A sentence longer than this is left to the Mac's recogniser.
    static let longest = 120
    static let rate = 16000

    private var sound: [Float] = [], words = false, over = false

    mutating func add(_ more: UnsafeBufferPointer<Float>) {
        guard !over else { return }
        sound.append(contentsOf: more)
        // Not at every piece: what is behind moves up each time.
        if !words, sound.count > (Kept.before + 1) * Kept.rate { sound.removeFirst(sound.count - Kept.before * Kept.rate) }
        if sound.count > Kept.longest * Kept.rate { over = true; sound = [] }
    }

    mutating func heardWords() { words = true }

    /// Nil if there is nothing to ask about.
    var all: [Float]? { sound.isEmpty ? nil : sound }
}

/// Passes on what was heard. A sentence that the second ear was asked about waits for its text, and what he says meanwhile
/// waits behind it, so that his messages keep their order. Without an answer in time the Mac's text is the message.
/// Everything here is called on one queue.
final class Later {
    /// How long a sentence waits, from the question on: a short one takes 0.1 to 0.3 s, one of a minute 1.6 s. While other work
    /// fills the graphics chip a short one took 2 s. (First values: `waited` tells what it costs him.)
    static func patience(for seconds: Double) -> Double { 2.5 + seconds / 40 }

    private let emit: ([String: Any]) -> Void, now: () -> Double, after: (Double, @escaping () -> Void) -> Void
    private var due: [Int: (asked: Double, until: Double)] = [:]                 // the sentences asked about
    private var better: [Int: (text: String, took: Double?)] = [:]              // what the second ear answered; nil: it is gone
    private var waiting: [(id: Int, text: String, since: Double)] = []          // the Mac's final texts not passed on yet
    private var latest: String?                                                 // what he has said since

    init(emit: @escaping ([String: Any]) -> Void, now: @escaping () -> Double, after: @escaping (Double, @escaping () -> Void) -> Void) {
        self.emit = emit; self.now = now; self.after = after
    }

    /// A new request is open. While a sentence still waits, `still` keeps its words on the screen.
    func armed() {
        latest = nil
        emit(waiting.isEmpty ? ["t": "ready"] : ["t": "ready", "still": true])
    }

    func asked(_ id: Int, seconds: Double) { due[id] = (now(), now() + Later.patience(for: seconds)) }

    func answered(_ id: Int, _ text: String) {
        better[id] = (text, due[id].map { now() - $0.asked })
        passOn()
    }

    /// The second ear is gone: nothing waits for it any more.
    func alone() {
        for id in due.keys where better[id] == nil { better[id] = ("", nil) }
        passOn()
    }

    func partial(_ text: String) {
        if waiting.isEmpty { emit(["t": "partial", "text": text]) } else { latest = text }
    }

    func final(_ id: Int, _ text: String) {
        latest = nil
        waiting.append((id, text, now()))
        if let until = due[id]?.until, better[id] == nil { after(max(0, until - now())) { [weak self] in self?.passOn() } }
        passOn()
    }

    private func ms(_ seconds: Double) -> Int { Int((seconds * 1000).rounded()) }

    private func passOn() {
        while let first = waiting.first {
            if let until = due[first.id]?.until, better[first.id] == nil, now() < until { return }
            let asked = due.removeValue(forKey: first.id) != nil, answer = better.removeValue(forKey: first.id)
            let second = answer?.text ?? ""
            waiting.removeFirst()
            emit(["t": "final", "text": second.contains { $0.isLetter || $0.isNumber } ? second : first.text])
            guard asked else { continue }
            var cost: [String: Any] = ["t": "waited", "ms": ms(now() - first.since)]
            if let took = answer?.took { cost["took"] = ms(took) }
            emit(cost)
        }
        if let text = latest { latest = nil; emit(["t": "partial", "text": text]) }
    }
}
