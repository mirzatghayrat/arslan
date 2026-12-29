// The checks of packaging/listen/voice/Mouth.swift, Hearing.swift and Openings.swift, compiled with them by test_voice_mouth.py. The
// engine renders into memory (manual rendering), so nothing is played and no device or microphone is opened.
//
// Nothing here hopes that a sleep was short or long enough: the mouth's clock moves only in `pass`, and `hear` goes on only when the
// player has reported all that it played. A slow machine makes the checks slow and changes no answer.
//
// A sentence is told apart by its loudness: every sample of sentence 1 is 0.1, of sentence 2 is 0.2, and so on.
import AVFoundation
import Foundation

let queue = DispatchQueue(label: "checks")
var failures = 0
func expect(_ ok: Bool, _ what: String) { print(ok ? "ok   \(what)" : "FAIL \(what)"); if !ok { failures += 1 } }
/// For what must come sooner or later: without it nothing after it means anything.
func neverCame(_ what: String) -> Never { print("FAIL \(what), after 20 seconds"); exit(1) }

/// A player that knows what it was given, so that its reports can be waited for.
final class Player: AVAudioPlayerNode {
    private var due: [(left: Int, back: DispatchSemaphore)] = []               // on `queue` only
    override func scheduleBuffer(_ b: AVAudioPCMBuffer, completionCallbackType type: AVAudioPlayerNodeCompletionCallbackType,
                                 completionHandler: AVAudioPlayerNodeCompletionHandler? = nil) {
        let back = DispatchSemaphore(value: 0); due.append((Int(b.frameLength), back))
        super.scheduleBuffer(b, completionCallbackType: type) { completionHandler?($0); back.signal() }
    }
    override func stop() { due = []; super.stop() }
    var hasMore: Bool { !due.isEmpty }
    /// The pieces that came to their end in the `frames` just heard.
    func ended(_ frames: Int) -> [DispatchSemaphore] {
        var room = frames, ends: [DispatchSemaphore] = []
        while !due.isEmpty, due[0].left <= room { room -= due[0].left; ends.append(due.removeFirst().back) }
        if !due.isEmpty { due[0].left -= room }
        return ends
    }
}

final class Bench {
    private var time = 100.0, timers: [(at: Double, run: () -> Void)] = [], player = Player()
    var lines: [[String: Any]] = []
    var engine = AVAudioEngine()
    let mouth: Mouth
    var render: Mouth.Render = { _, _, each in each(nil) }

    init(ownClock: Bool = true) {
        var late: Bench?
        let emit: ([String: Any]) -> Void = { late?.lines.append($0) }, render: Mouth.Render = { late?.render($0, $1, $2) }
        mouth = ownClock ? Mouth(queue: queue, emit: emit, render: render, now: { late!.time },
                                 after: { late!.timers.append((late!.time + max($0, 1e-6), $1)) })
                         : Mouth(queue: queue, emit: emit, render: render)
        late = self
        mouth.heard = .dataRendered
        mouth.newPlayer = { late!.player = Player(); return late!.player }
        open()
    }

    /// A new engine, as after a change of the device.
    func open() {
        let next = AVAudioEngine()
        try! next.enableManualRenderingMode(.offline, format: Mouth.format, maximumFrameCount: 2400)
        queue.sync { mouth.connect(to: next) }
        next.prepare(); try! next.start()
        engine = next
        queue.sync { mouth.engineStarted() }
    }

    /// The only thing that moves the clock; what falls due on the way runs at its time.
    func pass(_ seconds: Double) {
        queue.sync {
            let end = time + seconds
            while let i = timers.indices.filter({ timers[$0].at <= end }).min(by: { timers[$0].at < timers[$1].at }) {
                let t = timers.remove(at: i); time = max(time, t.at); t.run()
            }
            time = end
        }
    }

    func pcm(_ level: Double, _ seconds: Double) -> Data {
        let v = Int16(level * 32767).littleEndian
        return withUnsafeBytes(of: v) { b in Data((0..<Int(seconds * 24000)).flatMap { _ in b }) }
    }
    func sound(_ n: Int, _ s: Int, _ seconds: Double = 0.2, last: Bool = true) {
        let d = pcm(Double(s) / 10, seconds); queue.sync { mouth.sound(n: n, s: s, pcm: d, last: last) }
    }
    func end(_ n: Int) { on { $0.end(n: n) } }
    func on(_ f: @escaping (Mouth) -> Void) { queue.sync { f(mouth) } }

    /// What is heard in the next `seconds` of sound, as (sentence, seconds) runs; 0 is silence. For the mouth no time passes.
    func hear(_ seconds: Double) -> [(Int, Double)] {
        let out = AVAudioPCMBuffer(pcmFormat: Mouth.format, frameCapacity: 1200)!
        var runs: [(Int, Int)] = []
        for _ in 0..<Int((seconds * 20).rounded()) {
            let more = queue.sync { player.hasMore }, limit = Date() + 20
            var loud = 0
            repeat {
                guard try! engine.renderOffline(1200, to: out) == .success else { break }
                loud = (0..<Int(out.frameLength)).filter { abs(out.floatChannelData![0][$0]) > 0.05 }.count
                if loud > 0 || !more { break }
                usleep(1000)                               // the player takes a piece in on a thread of its own, and has not yet
            } while Date() < limit
            if more, loud == 0 { neverCame("what the player was given is heard") }
            for i in 0..<Int(out.frameLength) {
                let k = Int((abs(out.floatChannelData![0][i]) * 10).rounded())
                if let l = runs.last, l.0 == k { runs[runs.count - 1].1 += 1 } else { runs.append((k, 1)) }
            }
            let ended = queue.sync { player.ended(loud) }
            for e in ended where e.wait(timeout: .now() + 20) == .timedOut { neverCame("a piece that was heard is reported") }
            queue.sync {}                                  // and the mouth has done what it does then
        }
        return runs.map { ($0.0, Double($0.1) / 24000) }.filter { $0.1 > 0.01 }
    }
    func order(_ runs: [(Int, Double)]) -> [Int] { runs.map { $0.0 }.filter { $0 > 0 } }
    func said(_ t: String) -> [[String: Any]] { queue.sync { lines.filter { $0["t"] as? String == t } } }
}
/// What the ear does with sound, as main.swift does it: the sound goes to the open request, a dropped one is replaced.
final class EarBench {
    var hearing = Hearing(), id: Int, requests: [Int: String] = [:], levels: [Float?] = []
    init() { id = hearing.renew() }
    /// `what` is in the air for `seconds`, in buffers of 20 ms.
    func air(_ what: Character, _ seconds: Double, sounding: Bool = false) {
        for _ in 0..<Int((seconds * 50).rounded()) {
            let v = hearing.take(peak: 0.5, seconds: 0.02, sounding: sounding)
            if v.passes, hearing.accepts(id), requests[id]?.last != what { requests[id, default: ""].append(what) }
            if v.drops { expect(!hearing.counts(id), "a dropped request stops counting at once, before a fresh one is armed"); id = hearing.renew() }
            if v.due { levels.append(v.his) }
        }
    }
    func mute(_ m: Bool) { if hearing.setMuted(m) { expect(!hearing.counts(id), "a mute ends what was half said at once"); id = hearing.renew() } }
    /// The words that can still become a message.
    var held: String { requests[id] ?? "" }
    var everPassed: Set<Character> { Set(requests.values.joined()) }
}
/// The openings as main.swift does them: whatever is planned is carried out, however often it was planned.
final class OpeningBench {
    var rules = Openings(), now = 0.0, planned: [Double] = [], opened: [(id: Int, way: Bool)] = [], firsts = 0
    var id: Int { opened.last!.id }
    func open(works: Bool = true) {
        let o = rules.begin(); opened.append((o.id, o.outputInInputRate))
        if works { if rules.opened(at: now) { firsts += 1 } } else if let w = rules.failed() { planned.append(w) }
    }
    func changed(_ id: Int, running: Bool = false) { if let w = rules.changed(id, running: running, at: now) { planned.append(w) } }
    func settled(_ id: Int, running: Bool) { if let w = rules.settled(id, running: running, at: now) { planned.append(w) } }
    func carryOut(works: Bool = true) { let n = planned.count; planned = []; for _ in 0..<n { now += 0.4; open(works: works) } }
}
func near(_ a: Double, _ b: Double) -> Bool { abs(a - b) < 0.03 }

@main struct Checks {
    static func main() {
        if CommandLine.arguments.contains("--system-voice") { systemVoiceCheck() }
        if CommandLine.arguments.contains("--raise") { raiseCheck() }
        do {
            let b = Bench()
            b.sound(1, 1, last: false); b.sound(1, 2); b.sound(1, 1); b.end(1)
            let h = b.hear(1)
            expect(b.order(h) == [1, 2] && near(h.first?.1 ?? 0, 0.4), "sentences are heard in the order they were begun, a late piece in its place")
            expect(b.said("speaking").map { $0["s"] as? Int } == [1, 2], "each sentence is named when it starts")
            expect(b.said("quiet").count == 1, "one line says that the speech is over")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(0.1)
            expect(b.said("quiet").isEmpty, "not quiet while a sentence is still being heard")
        }
        do {
            let b = Bench(); let d = b.pcm(0.3, 0.2)
            b.on { $0.sound(n: 1, s: 3, pcm: d.prefix(2401), last: false); $0.sound(n: 1, s: 3, pcm: d.dropFirst(2401), last: true) }
            let h = b.hear(0.5)
            expect(b.order(h) == [3] && near(h.first?.1 ?? 0, 0.2), "a sample cut in two between pieces is put together")
        }
        do {
            let b = Bench(); b.sound(4, 1); b.sound(4, 2); _ = b.hear(0.1); b.on { $0.wordsHeard() }
            expect(b.order(b.hear(0.4)).isEmpty, "his words stop the sound at once")
            let s = b.said("stopped")
            expect(s.count == 1 && s[0]["n"] as? Int == 4 && s[0]["s"] as? Int == 1 && s[0]["by"] as? String == "voice", "the stop names the speech, the sentence and that it was his voice")
            b.sound(4, 3); b.on { $0.wordsOver() }
            expect(b.order(b.hear(0.4)).isEmpty, "what still arrives of a stopped speech is dropped")
            b.sound(5, 2); b.end(5)
            expect(b.order(b.hear(0.4)) == [2], "the next speech is heard")
            expect(b.said("quiet").count == 1, "a stopped speech is not also reported as over")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(0.1); b.on { $0.stop(by: "click") }
            expect(b.order(b.hear(0.3)).isEmpty && b.said("stopped").first?["by"] as? String == "click", "a click stops it")
            b.on { $0.stop(by: "click") }
            expect(b.said("stopped").count == 1, "with nothing to stop there is no second line")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(0.5); b.on { $0.stop(by: "click") }; b.sound(1, 2)
            expect(b.order(b.hear(0.4)).isEmpty, "a click between two sentences drops the ones still to come")
        }
        do {
            let b = Bench(); b.on { $0.wordsHeard() }; b.sound(1, 1); b.on { $0.wordsHeard() }
            expect(b.order(b.hear(0.4)).isEmpty, "Arslan does not begin while he is in the middle of a sentence")
            b.on { $0.wordsOver() }
            expect(b.order(b.hear(0.4)) == [1] && b.said("stopped").isEmpty, "it begins when he is done, and nothing was lost")
        }
        do {
            let b = Bench(); b.on { $0.pause = 0.2; $0.wordsHeard() }; b.sound(1, 1); b.pass(0.12)
            b.on { $0.wordsHeard() }; b.pass(0.19)
            expect(b.order(b.hear(0.1)).isEmpty, "while words keep coming it waits")
            b.pass(0.02)
            expect(b.order(b.hear(0.4)) == [1], "a stray word whose end is never reported does not keep it silent")
        }
        do {
            let b = Bench(); b.on { $0.pause = 0.1; $0.calm = 0.15; $0.longest = 0.8; $0.wordsHeard() }; b.sound(1, 1)
            for _ in 0..<6 { b.on { $0.voiceHeard() }; b.pass(0.05) }
            expect(b.order(b.hear(0.1)).isEmpty, "while his voice goes on it waits, however late the words come")
            b.pass(0.11)
            expect(b.order(b.hear(0.4)) == [1], "and begins once he is silent")
            b.on { $0.stop(by: "click"); $0.wordsHeard() }; b.sound(2, 2)
            for _ in 0..<15 { b.on { $0.voiceHeard() }; b.pass(0.05) }
            expect(b.order(b.hear(0.1)).isEmpty, "a noise that goes on is waited for, for a while")
            for _ in 0..<5 { b.on { $0.voiceHeard() }; b.pass(0.05) }
            expect(b.order(b.hear(0.4)) == [2], "a noise that never ends and brings no words does not keep it silent")
        }
        do {
            let b = Bench(ownClock: false); b.on { $0.pause = 0.05; $0.calm = 0.05; $0.wordsHeard(); $0.voiceHeard() }; b.sound(1, 1)
            var h: [Int] = []
            for _ in 0..<2000 where h.isEmpty { usleep(10_000); h = b.order(b.hear(0.2)) }
            expect(h == [1], "the clock of the Mac, which the helper has, ends the wait too")
        }
        do {
            let b = Bench(); b.on { $0.calm = 0.2; $0.wordsHeard(); $0.voiceHeard(); $0.wordsOver() }; b.sound(1, 1); b.end(1); b.pass(0.19)
            expect(b.order(b.hear(0.2)).isEmpty, "his sentence is reported as over and he talks on: Arslan does not begin")
            b.on { $0.wordsHeard(); $0.voiceHeard(); $0.wordsOver() }
            expect(b.said("stopped").isEmpty, "so his next words lose nothing")
            b.pass(0.19)
            expect(b.order(b.hear(0.2)).isEmpty, "and the wait starts afresh with them")
            b.pass(0.02)
            expect(b.order(b.hear(0.4)) == [1], "it begins once he is silent")
        }
        do {
            let b = Bench(); b.sound(1, 1, 0.2, last: false); b.sound(1, 1, 0.2); b.sound(1, 2); b.end(1)
            _ = b.hear(0.3); b.on { $0.engineLost() }
            expect(b.said("quiet").isEmpty && b.said("stopped").isEmpty, "a change of the device is no end of the speech")
            b.open(); let h = b.hear(1)
            expect(b.order(h) == [1, 2] && near(h.first { $0.0 == 1 }?.1 ?? 0, 0.2), "after it the speech goes on with the piece that was cut, not from the start")
            expect(b.said("quiet").count == 1 && b.said("speaking").count == 2, "and is reported once")
        }
        do {
            let b = Bench(); for s in 1...4 { b.sound(1, s) }; b.end(1); _ = b.hear(0.1)
            // The engine stops itself, long before anyone is told. If the sleep is too short this sees less, and is not red.
            b.engine.stop(); usleep(100_000); queue.sync {}
            expect(b.said("speaking").count == 1 && b.said("quiet").isEmpty, "an engine that stopped has played nothing more")
            b.on { $0.engineLost() }; b.open()
            expect(b.order(b.hear(1.2)) == [1, 2, 3, 4] && b.said("quiet").count == 1, "and after it all that was left is heard")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.sound(1, 2, last: false); var is_: [Bool] = []
            func ask() { is_.append(b.mouth.isSounding) }
            ask(); _ = b.hear(0.6); ask(); b.sound(1, 2); ask(); _ = b.hear(0.4); ask()
            b.sound(1, 3); ask(); b.on { $0.engineLost() }; ask(); b.open(); ask(); b.on { $0.stop(by: "click") }; ask()
            expect(is_ == [true, false, true, false, true, false, true, false], "Arslan sounds while a piece is with the player: not in a gap, not without a device, not after a stop \(is_)")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(1.5)
            expect(b.said("quiet").isEmpty, "a speech is not over before its end is said, however long the gap")
            b.on { $0.wordsHeard() }; b.sound(1, 2); b.on { $0.wordsOver() }
            expect(b.order(b.hear(0.4)).isEmpty, "words in a long gap inside one speech stop the rest of it")
            expect(b.said("stopped").first?["s"] as? Int == 1, "and the stop names the last sentence he heard")
            b.end(1); b.sound(1, 3)
            expect(b.order(b.hear(0.4)).isEmpty && b.said("quiet").isEmpty, "its end, when it comes, changes nothing")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.end(1); _ = b.hear(0.5)
            expect(b.said("quiet").count == 1, "after its end a speech is over when all is heard")
            b.on { $0.wordsHeard() }; b.on { $0.stop(by: "click") }
            expect(b.said("stopped").isEmpty, "then neither words nor a click stop anything")
            b.sound(2, 2); expect(b.order(b.hear(0.3)).isEmpty, "a speech that opens while he speaks waits")
            b.on { $0.wordsHeard() }; b.on { $0.wordsOver() }
            expect(b.order(b.hear(0.4)) == [2] && b.said("stopped").isEmpty, "and then plays")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.end(1); _ = b.hear(0.1); b.on { $0.wordsHeard(); $0.wordsOver() }
            expect(b.order(b.hear(0.4)).isEmpty && b.said("stopped").count == 1, "a speech whose end is said, but not yet heard, is still stopped")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(0.5); b.sound(2, 2); b.end(2); _ = b.hear(0.5)
            expect(b.said("quiet").count == 1, "a lost end is made up for by the next speech")
            let c = Bench(); c.sound(1, 1); _ = c.hear(0.5); c.on { $0.wordsHeard(); $0.wordsOver() }; c.sound(1, 2); c.sound(2, 3)
            expect(c.order(c.hear(0.6)) == [3], "a lost end never lets a stopped speech sound again, and the next one plays")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.sound(1, 2); b.end(1); b.sound(2, 3); _ = b.hear(0.3); b.on { $0.wordsHeard(); $0.wordsOver() }
            expect(b.order(b.hear(0.6)).isEmpty, "a stop takes all that has arrived, also the next speech")
            let s = b.said("stopped").first
            expect(s?["n"] as? Int == 1 && s?["s"] as? Int == 2 && s?["dropped"] as? Int == 2, "it names what he heard last, and the last speech that was dropped")
            b.sound(2, 4); expect(b.order(b.hear(0.4)).isEmpty, "and what still arrives of that one is dropped too")
        }
        do {
            let b = Bench(); b.sound(1, 1, last: false); b.end(1); _ = b.hear(0.5)
            expect(b.said("quiet").count == 1, "a sentence whose last piece was lost ends with its speech")
        }
        do {
            let b = Bench(); b.sound(1, 1); _ = b.hear(0.1); b.engine.stop(); b.on { $0.stop(by: "click") }; b.open(); b.sound(2, 2)
            expect(b.order(b.hear(0.4)) == [2], "a stop while the device is just going away does no harm")
        }
        do {
            let b = Bench(); b.sound(1, 1, last: false); b.sound(2, 2)
            expect(b.order(b.hear(1)) == [1, 2], "a speech whose end never came does not hold up the next")
        }
        do {
            let b = Bench(); var later: ((AVAudioPCMBuffer?) -> Void)?
            b.render = { _, _, each in later = each }
            b.on { $0.say(n: 1, s: 1, text: "x", language: "en-US") }; b.sound(1, 2)
            expect(b.order(b.hear(0.3)).isEmpty, "a sentence the system voice is still making keeps its place")
            let p = AVAudioPCMBuffer(pcmFormat: Mouth.format, frameCapacity: 4800)!; p.frameLength = 4800
            for i in 0..<4800 { p.floatChannelData![0][i] = 0.1 }
            queue.sync { later?(p); later?(nil) }
            expect(b.order(b.hear(1)) == [1, 2], "and is heard before the next")
            b.on { $0.say(n: 2, s: 1, text: "x", language: "en-US"); $0.stop(by: "click") }
            queue.sync { later?(p); later?(nil) }
            expect(b.order(b.hear(0.4)).isEmpty, "a stop also drops what is still being made")
        }
        do {
            let b = Bench(); b.render = { _, _, _ in }
            b.on { $0.patience = 0.1; $0.say(n: 1, s: 1, text: "x", language: "en-US") }; b.sound(1, 2)
            b.pass(0.09); expect(b.order(b.hear(0.2)).isEmpty, "a voice that has not answered yet is waited for")
            b.pass(0.02)
            expect(b.order(b.hear(0.4)) == [2], "a voice that never answers does not silence the rest")
            expect(b.said("error").first?["code"] as? String == "no-voice", "and is reported")
        }
        do {
            let b = Bench(); var later: ((AVAudioPCMBuffer?) -> Void)?
            b.render = { _, _, each in later = each }
            let p = AVAudioPCMBuffer(pcmFormat: Mouth.format, frameCapacity: 2400)!; p.frameLength = 2400
            for i in 0..<2400 { p.floatChannelData![0][i] = 0.1 }
            b.on { $0.patience = 0.2; $0.say(n: 1, s: 1, text: "x", language: "en-US") }; b.sound(2, 2)
            for _ in 0..<4 { b.pass(0.12); later?(p); queue.sync {} }
            queue.sync { later?(nil) }; let h = b.hear(1)
            expect(b.order(h) == [1, 2] && near(h.first?.1 ?? 0, 0.4) && b.said("error").isEmpty, "a voice at work is cut off neither by the clock nor by the next speech")
            b.on { $0.say(n: 3, s: 1, text: "x", language: "en-US") }; b.sound(3, 3); b.end(3)
            queue.sync { later?(p) }; b.pass(0.21)
            expect(b.order(b.hear(0.6)) == [1, 3], "a voice that stops half way does not silence the rest")
            expect(b.said("error").count == 1 && b.said("quiet").count == 1, "and is reported")
        }
        do {
            let b = Bench(); b.sound(1, 5); _ = b.hear(0.1)
            var loud: Float = 0                                      // the tap reports in its own time
            for _ in 0..<2000 where loud < 0.45 { loud = max(loud, b.mouth.takeLoudness()); usleep(10_000) }
            expect(abs(loud - 0.5) < 0.05, "how loud Arslan is can be read (\(loud))")
            _ = b.hear(0.4); _ = b.mouth.takeLoudness()
            for _ in 0..<200 where loud > 0.01 { _ = b.hear(0.1); usleep(10_000); loud = b.mouth.takeLoudness() }
            expect(loud < 0.01, "and falls back to nothing")
        }
        do {
            let b = Bench(); b.sound(3, 1); b.sound(3, 2); _ = b.hear(0.6); b.on { $0.stop(by: "click") }
            expect(b.said("stopped").first?["s"] as? Int == 2, "a stop between two sentences names the last one he heard")
            b.on { $0.wordsHeard() }; b.sound(4, 1); b.on { $0.stop(by: "click") }
            expect(b.said("stopped").last?["s"] as? Int == 0, "and none, if the speech had not begun")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.sound(1, 2); b.end(1); b.sound(2, 3); b.sound(2, 4, last: false); _ = b.hear(0.1)
            b.on { $0.takeBack(n: 2) }; b.sound(2, 5)
            let h = b.hear(1)
            expect(b.order(h) == [1, 2] && near(h.first?.1 ?? 0, 0.1), "a text taken back goes alone: what came before it is heard to its end, without a break")
            expect(b.said("stopped").isEmpty && b.said("quiet").count == 1, "it is no stop, and Arslan is quiet after the rest")
            b.sound(3, 6); b.end(3); expect(b.order(b.hear(0.4)) == [6], "the text that replaces it is heard")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.end(1); _ = b.hear(0.4); b.sound(2, 2); b.sound(2, 3); _ = b.hear(0.1); b.on { $0.takeBack(n: 2) }
            expect(b.order(b.hear(0.4)).isEmpty && b.said("quiet").count == 2, "a text taken back while it is heard ends at once")
            b.sound(3, 4); expect(b.order(b.hear(0.4)) == [4], "and the next one plays")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.end(1); b.sound(2, 2); b.on { $0.takeBack(n: 2) }
            b.sound(3, 3); b.end(3); b.on { $0.takeBack(n: 3) }; b.sound(4, 4); b.end(4)
            expect(b.order(b.hear(0.8)) == [1, 4] && b.said("quiet").count == 1, "one more taken back after another goes alone too")
        }
        do {
            let b = Bench(); b.sound(1, 1); b.sound(1, 2); b.end(1); b.sound(2, 3); _ = b.hear(0.1); b.on { $0.takeBack(n: 2); $0.wordsHeard(); $0.wordsOver() }
            expect(b.order(b.hear(0.6)).isEmpty && b.said("stopped").first?["n"] as? Int == 1, "his words still stop what is left")
        }
        do {
            let b = Bench(); var later: ((AVAudioPCMBuffer?) -> Void)?
            b.render = { _, _, each in later = each }
            b.on { $0.patience = 0.1; $0.say(n: 1, s: 1, text: "x", language: "en-US"); $0.takeBack(n: 1) }
            b.pass(0.2); queue.sync { later?(nil) }
            expect(b.said("error").isEmpty, "what was still being made of it is no fault of the voice")
        }
        earChecks()
        openingChecks()
        print(failures == 0 ? "ALL OK" : "\(failures) FAILED"); exit(failures == 0 ? 0 : 1)
    }

    /// h: he speaks. x: somebody or something else, or Arslan's own sound in the room.
    static func earChecks() {
        do {
            let e = EarBench(); e.air("h", 1)
            expect(e.held == "h" && e.levels.count == 10 && e.levels.allSatisfy { $0 == 0.5 }, "his words pass, and his level ten times a second")
        }
        do {
            let e = EarBench(); e.air("h", 0.5); e.mute(true); e.levels = []; e.air("x", 1)
            expect(!e.everPassed.contains("x"), "muted passes nothing")
            expect(e.levels.count == 10 && e.levels.allSatisfy { $0 == nil }, "muted reports no level of his, but still ten times a second")
            expect(e.held == "", "what was half said before a mute is gone")
            e.mute(false); e.air("k", 0.5)
            expect(e.held == "k", "and is not in the first sentence after it")
        }
        do {
            let e = EarBench(); e.mute(true); let id = e.id; e.mute(true); e.air("x", 0.2, sounding: true)
            expect(e.id == id && !e.everPassed.contains("x"), "muting twice changes nothing, and Arslan speaks on while he is muted")
        }
        do {
            let e = EarBench(); e.air("h", 0.5); let id = e.id; _ = e.hearing.end(); e.mute(true); e.air("x", 0.5)
            expect(e.id == id && e.hearing.counts(id) && e.held == "h", "a sentence that had ended before the mute still counts")
            e.id = e.hearing.renew(); e.air("x", 0.5); e.mute(false); e.air("k", 0.5)
            expect(e.held == "k", "and what he says while he is muted is in none")
        }
        do {
            let e = EarBench(); e.hearing.cleaned = false; e.air("h", 0.5); let id = e.id; _ = e.hearing.end(); e.air("x", 0.5, sounding: true)
            expect(e.id == id && e.held == "h", "nor is it lost when Arslan begins and there is no echo removal")
        }
        do {
            let e = EarBench(); e.hearing.cleaned = false; e.air("x", 0.3, sounding: true); e.hearing.cleaned = true; e.air("h", 0.3, sounding: true)
            expect(e.held == "h", "when echo removal is back he is heard at once")
            e.hearing.cleaned = false; e.air("x", 0.3, sounding: true)
            expect(e.held == "", "and when it goes again, the ear closes as it did the first time")
        }
        do {
            let e = EarBench(); e.air("h", 0.5); e.air("k", 0.5, sounding: true)
            expect(e.held == "hk", "with echo removal he is heard while Arslan speaks")
        }
        do {
            let e = EarBench(); e.hearing.cleaned = false; e.air("h", 0.3); e.levels = []; e.air("x", 1, sounding: true)
            expect(!e.everPassed.contains("x") && e.levels.dropFirst().allSatisfy { $0 == nil }, "without it nothing passes while Arslan sounds, and no level counts as his")
            expect(e.held == "", "what the open request held when the sound began is dropped")
            e.air("x", Hearing.tail - 0.04)
            expect(!e.everPassed.contains("x"), "nor in the tail, when the room still rings")
            e.air("x", 0.04); let id = e.id; e.air("h", 0.5)
            expect(e.held == "h" && e.id == id, "after it he is heard again, by a fresh request")
        }
        do {
            let e = EarBench(); e.hearing.cleaned = false
            e.air("x", 0.3, sounding: true); e.air("x", 0.2); e.air("x", 0.3, sounding: true); e.air("x", Hearing.tail - 0.04)
            expect(e.everPassed.isEmpty, "a gap between two sentences does not open the ear")
        }
        do {
            let e = EarBench(); e.air("h", 0.3)
            expect(e.hearing.end() && !e.hearing.end(), "a sentence is ended once")
            e.air("x", 0.3)
            expect(e.held == "h", "nothing is added to a sentence that has ended")
        }
    }

    static func openingChecks() {
        do {
            let b = OpeningBench(); b.open(); let first = b.id; b.now = 10
            b.changed(first); b.changed(first); b.changed(first); b.settled(first, running: false)
            expect(b.planned.count == 1, "several notices of one device change plan one opening")
            b.carryOut(); b.changed(first); b.settled(first, running: false)
            expect(b.opened.count == 2 && b.planned.isEmpty, "a late notice of the engine before does not touch the new one")
            expect(b.opened.map { $0.way } == [true, false], "and the next opening connects the output the other way")
            b.now += 0.2; b.changed(b.id)
            expect(b.planned.count == 1, "the new engine's own loss counts again, also right after it was opened")
        }
        do {
            let b = OpeningBench(); b.open(); b.now = 0.5; b.changed(b.id, running: true)
            expect(b.planned.isEmpty, "the change an opening causes itself plans nothing while the engine runs")
            b.now = 5; b.changed(b.id, running: true)
            expect(b.planned == [0.4], "a later change opens again, also if the engine still runs")
        }
        do {
            let b = OpeningBench(); b.open(); b.now = 3; b.settled(b.id, running: false)
            expect(b.planned.count == 1, "an engine that stopped silently is opened again")
            b.changed(b.id)
            expect(b.planned.count == 1, "and only once, if a notice comes after all")
        }
        do {
            let b = OpeningBench(); b.open(); b.now = 3; b.settled(b.id, running: true)
            expect(b.planned.isEmpty, "an engine that runs is left alone")
            b.changed(b.id); b.carryOut()
            expect(b.opened.map { $0.way } == [true, true], "after an engine that ran, the first way comes first again")
            let id = b.id; expect(b.rules.isLive(id), "an engine that runs goes on being asked")
            b.now = 60; b.settled(id, running: false)
            expect(b.planned.count == 1 && !b.rules.isLive(id), "one that stops much later without a notice is opened again, and no longer asked")
        }
        do {
            let b = OpeningBench(); b.open(works: false); b.changed(b.id)
            expect(b.planned.count == 1, "a failed opening and its notice plan one opening")
            for _ in 0..<4 { b.carryOut(works: false) }
            expect(b.opened.count == 5 && b.planned.count == 1, "it goes on trying")
            b.carryOut(works: false)
            expect(b.opened.count == 6 && b.planned.isEmpty, "and gives up after six, if none ever opened")
        }
        do {
            let b = OpeningBench(); b.open(); b.now = 10; b.changed(b.id)
            for _ in 0..<8 { b.carryOut(works: false) }
            expect(b.planned == [3], "once it was open it never gives up, only waits longer")
            b.carryOut()
            expect(b.firsts == 1, "the first opening is reported once")
        }
    }

    /// The audio system raises where Swift cannot catch it, as it does in the helper: on a queue.
    static func raiseCheck() -> Never {
        endInWords { print("in words: \($0)"); exit(7) }
        queue.async { AVAudioEngine().connect(AVAudioPlayerNode(), to: AVAudioPlayerNode(), format: nil) }
        RunLoop.main.run(until: Date() + 10); exit(1)
    }

    /// The Mac's own voice, made into memory; nothing is played.
    static func systemVoiceCheck() -> Never {
        var frames = 0, peak: Float = 0
        systemVoice("好，那个 build 过了。", "zh-CN") { b in
            guard let b else { print("frames \(frames) peak \(peak)"); exit(frames > 12000 && peak > 0.05 ? 0 : 1) }
            frames += Int(b.frameLength); for i in 0..<Int(b.frameLength) { peak = max(peak, abs(b.floatChannelData![0][i])) }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) { print("no answer"); exit(1) }
        RunLoop.main.run(); exit(1)
    }
}
