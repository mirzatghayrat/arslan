// The playing side of arslan-voice: which sentence is heard when, and what a stop drops.
//
// It knows nothing of the microphone, so its checks run it without one (tests/server/voice). Everything here is called
// on the queue it was made with; only `takeLoudness` and `isSounding` may be read from elsewhere.
//
// `n` numbers one speech of Arslan, always upwards; `s` a sentence in it. A speech is one stretch of text that the
// model writes without stopping; what it says after its next piece of work is a new one. The server says where a speech
// ends. Until then it is open, also in a gap where nothing sounds, and his words in that gap stop it like any others.
// If the end is lost, the speech stays open until the next one arrives.
//
// A stop ends all that has arrived for good: whatever still comes with those numbers is dropped, so nobody has to be
// told in time. The server gives the next speech a new number.
import AVFoundation
import Foundation

final class Mouth {
    typealias Render = (_ text: String, _ language: String, _ each: @escaping (AVAudioPCMBuffer?) -> Void) -> Void

    /// What the player takes: 24 kHz mono, as Google sends it.
    static let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24000, channels: 1, interleaved: false)!

    private enum Progress { case waiting, given, heard }
    private final class Piece {
        let buffer: AVAudioPCMBuffer
        var progress = Progress.waiting
        init(_ b: AVAudioPCMBuffer) { buffer = b }
    }
    private final class Sentence {
        let n: Int, s: Int
        var pieces: [Piece] = [], complete = false, rendering = false, named = false
        var half: UInt8?                       // a sample cut in two between pieces
        init(_ n: Int, _ s: Int) { self.n = n; self.s = s }
    }

    /// How long the system voice may take, for its first piece and for each one after it, before its sentence is given up.
    var patience: TimeInterval = 5
    /// How long after his last word Arslan may begin although nobody said that his sentence was over: a stray word must
    /// not keep it silent.
    var pause: TimeInterval = 3
    /// But words come late, up to 2.5 s after they were said. So Arslan also waits until his voice has been silent this
    /// long, though no longer than `longest` after his last word: a noise that goes on brings no words. (First values.)
    var calm: TimeInterval = 1, longest: TimeInterval = 8
    /// When a piece counts as heard. The checks render into memory, where the engine never reports `dataPlayedBack`.
    var heard = AVAudioPlayerNodeCompletionCallbackType.dataPlayedBack
    /// The player for a new engine. The checks take one that knows what it has played.
    var newPlayer: () -> AVAudioPlayerNode = { AVAudioPlayerNode() }

    private let queue: DispatchQueue, emit: ([String: Any]) -> Void, render: Render
    private let now: () -> Double, after: (Double, @escaping () -> Void) -> Void
    private var player = AVAudioPlayerNode()
    private var sentences: [Sentence] = []
    private var newest = 0, stopped = 0        // the highest speech seen, and the highest that was dropped by a stop
    private var ended = 0                      // the highest speech that gets no more sentences
    private var taken = 0                      // the last speech that was taken back
    private var reached = (n: 0, s: 0)         // the last sentence that began to be heard
    private var life = 0                       // counts the player's restarts: its callbacks from before one mean nothing
    private var running = false                // there is a started engine
    private var begun = false                  // Arslan is in the middle of saying something, sounding or not
    private var heTalks = false, words = 0     // he is in the middle of a sentence; how often words of his came
    private var lastWord = 0.0, lastVoice = 0.0

    private let lock = NSLock()
    private var loudest: Float = 0, sounding = false

    /// `now` and `after` are the one clock of every wait in here; `after` calls back on `queue`. The checks bring their own.
    init(queue: DispatchQueue, emit: @escaping ([String: Any]) -> Void, render: @escaping Render = systemVoice,
         now: @escaping () -> Double = { ProcessInfo.processInfo.systemUptime }, after: ((Double, @escaping () -> Void) -> Void)? = nil) {
        self.queue = queue; self.emit = emit; self.render = render; self.now = now
        self.after = after ?? { queue.asyncAfter(deadline: .now() + $0, execute: $1) }
    }

    // MARK: what the shell sends

    /// A piece of a sentence, 16-bit little-endian samples.
    func sound(n: Int, s: Int, pcm: Data, last: Bool) {
        guard let x = sentence(n, s) else { return }
        if let b = decode(pcm, into: x) { x.pieces.append(Piece(b)) }
        if last { x.complete = true }
        advance()
    }

    /// A sentence for the Mac's own voice. It keeps its place while it is being made.
    func say(n: Int, s: Int, text: String, language: String) {
        guard let x = sentence(n, s) else { return }
        x.rendering = true
        render(text, language) { [weak self] b in
            self?.queue.async {
                guard let b = b else { self?.made(x); return }
                if x.rendering, b.frameLength > 0 { x.pieces.append(Piece(b)); self?.waitForMore(x); self?.advance() }
            }
        }
        waitForMore(x)
    }

    /// Gives the sentence up if its next piece does not come.
    private func waitForMore(_ x: Sentence) {
        let have = x.pieces.count
        after(patience) { [weak self] in if x.pieces.count == have { self?.made(x, whole: false) } }
    }

    private func made(_ x: Sentence, whole: Bool = true) {
        guard x.rendering else { return }
        x.rendering = false; x.complete = true
        if x.pieces.isEmpty || !whole, x.n > stopped {
            emit(["t": "error", "code": "no-voice", "msg": x.pieces.isEmpty ? "the system voice made no sound" : "the system voice stopped half way"])
        }
        advance()
    }

    /// Speech `n` gets no more sentences: sent after the last piece of its last one.
    func end(n: Int) { close(upTo: n); advance() }

    /// Drops all that has arrived, and what is still to come of it, also between two sentences. The line names the last
    /// sentence that he heard, or was hearing, and the last speech that was dropped; sentence 0 if he heard nothing.
    func stop(by: String) {
        guard newest > stopped, newest > ended || !sentences.isEmpty else { return }
        let at = reached.n > stopped ? reached : (n: newest, s: 0)
        emit(["t": "stopped", "n": at.n, "s": at.s, "dropped": newest, "by": by])
        stopped = newest; sentences = []; begun = false; life += 1
        setSounding(false)
        if running { player.stop(); play() }
    }

    /// Speech `n`, the newest, was a draft that was not right. It goes alone; what came before it is heard to its end.
    /// Nothing is said of it: he stopped nothing.
    func takeBack(n: Int) {
        guard n > stopped, n >= newest else { return }
        newest = n; taken = n; close(upTo: n)
        let sounds = sentences.first?.n == n
        for x in sentences where x.n == n { x.rendering = false }
        sentences.removeAll { $0.n == n }
        if sounds { life += 1; if running { player.stop(); play() } }
        advance()
    }

    // MARK: what the ear reports

    /// Recognised words: they stop Arslan if it is in the middle of a speech, and keep it from beginning until `wordsOver`.
    func wordsHeard() {
        if begun { stop(by: "voice") }
        heTalks = true; words += 1; lastWord = now()
        waitForHim(words, pause)
    }

    /// His voice was loud enough to be one. This cannot be Arslan's own echo keeping it silent: while he talks nothing of
    /// Arslan is played, his words having stopped it; and `longest` ends the wait whatever is heard.
    func voiceHeard() { lastVoice = now() }

    private func waitForHim(_ word: Int, _ wait: TimeInterval) {
        after(wait) { [weak self] in
            guard let self = self, self.heTalks, word == self.words else { return }
            let silent = self.now() - self.lastVoice
            if silent >= self.calm || self.now() - self.lastWord >= self.longest { return self.mayBegin() }
            self.waitForHim(word, self.calm - silent)
        }
    }

    /// His sentence is reported as over. If his voice was there a moment ago he is talking on, and the words of that come
    /// late: Arslan waits as it does after a word, or they would drop what it had just begun to say.
    func wordsOver() {
        let silent = now() - lastVoice
        if silent >= calm { mayBegin() } else { waitForHim(words, calm - silent) }
    }

    private func mayBegin() { heTalks = false; advance() }

    // MARK: the engine, which is replaced when the device changes

    func connect(to engine: AVAudioEngine) {
        engineLost()
        player = newPlayer()
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: Mouth.format)
        player.installTap(onBus: 0, bufferSize: 2400, format: nil) { [weak self] b, _ in
            guard let self = self, let d = b.floatChannelData else { return }
            var p: Float = 0
            for i in 0..<Int(b.frameLength) { p = max(p, abs(d[0][i])) }
            self.lock.lock(); self.loudest = max(self.loudest, p); self.lock.unlock()
        }
    }

    func engineStarted() { running = true; play(); advance() }

    /// What was given to the player and not heard waits again.
    func engineLost() {
        running = false; life += 1
        for x in sentences { for p in x.pieces where p.progress == .given { p.progress = .waiting } }
        setSounding(false)
    }

    // MARK: read from any thread

    /// The loudest sample since the last call.
    func takeLoudness() -> Float { lock.lock(); defer { loudest = 0; lock.unlock() }; return loudest }
    var isSounding: Bool { lock.lock(); defer { lock.unlock() }; return sounding }

    // MARK: -

    /// Some versions of macOS raise when the engine is not running, and a device change stops it before anyone is told.
    private func play() { if player.engine?.isRunning == true { player.play() } }

    private func setSounding(_ b: Bool) { lock.lock(); sounding = b; lock.unlock() }

    private func sentence(_ n: Int, _ s: Int) -> Sentence? {
        guard n > stopped, n != taken else { return nil }
        newest = max(newest, n)
        if let x = sentences.first(where: { $0.n == n && $0.s == s }) { return x.complete || x.rendering ? nil : x }
        close(upTo: n - 1)                     // an end may have been lost on the way
        let x = Sentence(n, s); sentences.append(x); return x
    }

    private func close(upTo n: Int) {
        ended = max(ended, n)
        for x in sentences where x.n <= n && !x.rendering { x.complete = true }
    }

    private func decode(_ pcm: Data, into x: Sentence) -> AVAudioPCMBuffer? {
        var bytes = [UInt8](); bytes.reserveCapacity(pcm.count + 1)
        if let h = x.half { bytes.append(h); x.half = nil }
        bytes.append(contentsOf: pcm)
        if bytes.count % 2 == 1 { x.half = bytes.removeLast() }
        let n = bytes.count / 2
        guard n > 0, let b = AVAudioPCMBuffer(pcmFormat: Mouth.format, frameCapacity: AVAudioFrameCount(n)) else { return nil }
        b.frameLength = AVAudioFrameCount(n)
        for i in 0..<n { b.floatChannelData![0][i] = Float(Int16(bitPattern: UInt16(bytes[2 * i]) | UInt16(bytes[2 * i + 1]) << 8)) / 32768 }
        return b
    }

    /// Gives the player all that may be heard next, and says what has changed.
    private func advance() {
        while let x = sentences.first, x.complete, x.pieces.allSatisfy({ $0.progress == .heard }) { sentences.removeFirst() }
        if sentences.isEmpty {
            setSounding(false)
            if begun, ended >= newest { begun = false; emit(["t": "quiet"]) }
            return
        }
        guard running, begun || !heTalks else { return }
        // Only one speech is given at a time: what the player has got cannot be taken back without cutting it short.
        for x in sentences where x.n == sentences[0].n {
            for p in x.pieces where p.progress == .waiting { give(p) }
            if !x.complete { break }
        }
        let x = sentences[0]
        if !x.named, !x.pieces.isEmpty { x.named = true; reached = (x.n, x.s); emit(["t": "speaking", "n": x.n, "s": x.s]) }
        setSounding(sentences.contains { $0.pieces.contains { $0.progress == .given } })
    }

    private func give(_ p: Piece) {
        p.progress = .given; begun = true
        let now = life
        player.scheduleBuffer(p.buffer, completionCallbackType: heard) { [weak self] _ in
            self?.queue.async {
                // An engine that stops hands back all it still held, as if it had been played, before anyone is told of
                // the change (measured 2026-12-24). Such a piece is heard again after it. Asked here and not in the
                // callback, where the engine is still stopping and the question would never be answered.
                guard let self = self, self.life == now, self.player.engine?.isRunning == true else { return }
                p.progress = .heard; self.advance()
            }
        }
    }
}

/// The Mac's own voice, made into memory, so that it is played by the engine that removes its echo. `each(nil)` is the end.
func systemVoice(_ text: String, _ language: String, _ each: @escaping (AVAudioPCMBuffer?) -> Void) {
    DispatchQueue.main.async {
        let u = AVSpeechUtterance(string: text); u.voice = AVSpeechSynthesisVoice(language: language)
        let voice = AVSpeechSynthesizer()
        var converter: AVAudioConverter?, over = false
        voice.write(u) { made in
            withExtendedLifetime(voice) {}                 // it stops when nobody holds it
            guard !over, let b = made as? AVAudioPCMBuffer else { return }
            if b.frameLength == 0 { over = true; return each(nil) }
            if converter == nil { converter = AVAudioConverter(from: b.format, to: Mouth.format) }
            let room = AVAudioFrameCount(Double(b.frameLength) * Mouth.format.sampleRate / b.format.sampleRate) + 32
            guard let c = converter, let out = AVAudioPCMBuffer(pcmFormat: Mouth.format, frameCapacity: room) else { return }
            var given = false
            c.convert(to: out, error: nil) { _, status in
                if given { status.pointee = .noDataNow; return nil }
                given = true; status.pointee = .haveData; return b
            }
            each(out)
        }
    }
}
