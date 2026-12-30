// The checks of packaging/listen/voice/Later.swift and SecondEar.swift, compiled with them by test_second_ear.py. No microphone,
// no model: the ear is arslan-ear itself with a stand-in for its library (fake_transcribe.c).
import Foundation

var failures = 0
func expect(_ ok: Bool, _ what: String) { print(ok ? "ok   \(what)" : "FAIL \(what)"); if !ok { failures += 1 } }
func done() -> Never { print(failures == 0 ? "ALL OK" : "\(failures) FAILED"); exit(failures == 0 ? 0 : 1) }

/// A clock that moves only when it is told to.
final class LaterBench {
    var lines: [String] = [], waits: [String] = [], time = 100.0, timers: [(at: Double, run: () -> Void)] = []
    lazy var later = Later(emit: { [unowned self] l in
        if l["t"] as! String == "waited" {                                   // numbers only, whatever he said
            waits.append(l.keys.sorted().map { $0 == "t" ? "" : "\($0) \(l[$0] as! Int)" }.filter { !$0.isEmpty }.joined(separator: ", "))
            return
        }
        lines.append((l["t"] as! String) + ((l["still"] as? Bool ?? false) ? "+" : "") + ((l["text"] as? String).map { " " + $0 } ?? ""))
    }, now: { [unowned self] in time }, after: { [unowned self] in timers.append((time + $0, $1)) })
    func pass(_ seconds: Double) {
        time += seconds
        let due = timers.filter { $0.at <= time }; timers.removeAll { $0.at <= time }
        due.forEach { $0.run() }
    }
    func said(_ expected: String...) -> Bool { defer { lines = [] }; if lines != expected { print("  got \(lines)") }; return lines == expected }
}

func keptChecks() {
    func add(_ k: inout Kept, _ value: Float, _ seconds: Double) {
        let piece = [Float](repeating: value, count: 320)
        for _ in 0..<Int(seconds * 50) { piece.withUnsafeBufferPointer { k.add($0) } }
    }
    var k = Kept()
    expect(k.all == nil, "nothing was heard: there is nothing to ask about")
    add(&k, 0, 60); add(&k, 1, 2); k.heardWords(); add(&k, 2, 30)
    let all = k.all ?? []
    expect(all.filter { $0 == 1 }.count == 32000 && all.filter { $0 == 2 }.count == 480_000, "the sentence is whole, also what he said before its first word was recognised")
    expect(all.filter { $0 == 0 }.count <= 7 * Kept.rate, "of a minute of silence before it only seconds are kept")
    add(&k, 3, 100)
    expect(k.all == nil, "a sentence that is too long is left to the Mac's recogniser")
}

func laterChecks() {
    do {
        let b = LaterBench(); b.later.armed(); b.later.partial("a"); b.later.final(1, "a b"); b.later.armed()
        expect(b.said("ready", "partial a", "final a b", "ready"), "without a second ear every line goes out as before, at once")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "mac"); b.later.armed(); b.later.partial("next"); b.later.partial("next one")
        expect(b.said("ready+"), "the sentence waits, the microphone does not; what he says meanwhile waits behind it")
        b.later.answered(1, "second")
        expect(b.said("final second", "partial next one"), "the second text is the message, then his newest words")
        b.pass(10); b.later.answered(1, "again"); b.later.partial("more")
        expect(b.said("partial more"), "a sentence is passed on once")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.answered(1, "second"); b.later.final(1, "mac"); b.later.armed()
        expect(b.said("final second", "ready"), "an answer that is there first costs no time")
    }
    for nothing in ["", " ", "…。"] {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "mac"); b.later.answered(1, nothing)
        expect(b.said("final mac"), "an answer without a word is none")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "mac"); b.later.armed(); b.pass(2.5)
        expect(b.said("ready+"), "it waits two and a half seconds and a little")
        b.pass(0.1); expect(b.said("final mac"), "then the Mac's text is the message")
        b.later.answered(1, "late"); b.later.armed(); expect(b.said("ready"), "an answer after that changes nothing")
        b.later.asked(2, seconds: 60); b.pass(3.9); b.later.final(2, "long"); b.pass(0.05); expect(b.said(), "a long one may take longer")
        b.pass(0.1); expect(b.said("final long"), "counted from the question, not from the Mac's text")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "one"); b.later.armed(); b.later.partial("tw")
        b.later.asked(2, seconds: 2); b.later.final(2, "two"); b.later.armed(); b.later.answered(2, "TWO")
        expect(b.said("ready+", "ready+"), "a later sentence does not overtake")
        b.later.answered(1, "ONE"); expect(b.said("final ONE", "final TWO"), "both in the order he spoke, without the old half")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "one"); b.later.armed(); b.later.partial("tw")
        b.time += 3; b.later.final(2, "two")                       // its timer is late
        expect(b.said("ready+", "final one", "final two"), "nor when both go at once is the half shown after its whole")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "one"); b.later.armed(); b.later.partial("half"); b.later.armed(); b.later.answered(1, "ONE")
        expect(b.said("ready+", "ready+", "final ONE"), "a mute drops what was half said since, and not the sentence before it")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.final(1, "one"); b.later.armed(); b.later.alone()
        expect(b.said("ready+", "final one"), "when the ear falls nothing waits any longer")
    }
    do {
        let b = LaterBench(); b.later.asked(1, seconds: 2); b.later.armed(); b.later.answered(1, "ghost"); b.later.final(2, "two")
        expect(b.said("ready", "final two"), "a sentence the Mac heard nothing of makes no message")
    }
}

func waitedChecks() {
    let b = LaterBench()
    b.later.final(1, "not asked about"); expect(b.waits == [], "a sentence nobody else was asked about counts for nothing")
    b.later.asked(2, seconds: 2); b.pass(0.1); b.later.final(2, "mac"); b.pass(0.2); b.later.answered(2, "second")
    b.later.asked(3, seconds: 2); b.pass(0.1); b.later.answered(3, "second"); b.pass(0.3); b.later.final(3, "mac")
    b.later.asked(4, seconds: 2); b.later.final(4, "mac"); b.pass(2.6)
    b.later.asked(5, seconds: 2); b.later.final(5, "mac"); b.pass(1); b.later.alone()
    expect(b.waits == ["ms 200, took 300", "ms 0, took 100", "ms 2600", "ms 1000"],
           "how long each waited beyond the Mac's text, and after how long the second one came, if it came")
    if b.waits.count != 4 { print("  got \(b.waits)") }
}

/// An ear that hangs costs two sentences their full wait. The third is not asked about, so it waits for nothing.
func hangs(_ folder: String, _ model: String) {
    SecondEar.memory = 0
    let queue = DispatchQueue(label: "checks"), ready = DispatchSemaphore(value: 0), b = LaterBench()
    let ear = SecondEar(folder: URL(fileURLWithPath: folder), model: model, locale: "zh-CN", queue: queue,
                        state: { _ in ready.signal() }, answered: { b.later.answered($0, $1) })!
    _ = ready.wait(timeout: .now() + 15)
    var waited: [Double] = []
    for id in 1...4 {
        queue.sync {
            if ear.ask(id, [4]) { b.later.asked(id, seconds: 2) }
            b.later.final(id, "mac")
            let began = b.time
            while b.lines.isEmpty, b.time < began + 10 { b.pass(0.1) }
            waited.append(b.time - began); b.lines = []
        }
    }
    expect(waited[0] > 2.5 && waited[1] > 2.5 && waited[2] == 0 && waited[3] == 0, "an ear that hangs costs two sentences their wait, and no third")
    print("  waited \(waited)")
}

/// `folder` holds arslan-ear with the stand-in.
func live(_ folder: String, _ model: String) {
    SecondEar.memory = 0                                          // the machine that runs the tests may have less
    _ = open("/etc/hosts", O_RDONLY)                              // left open, for the ear to inherit if it can
    let queue = DispatchQueue(label: "checks"), more = DispatchSemaphore(value: 0)
    var states: [Bool] = [], answers: [Int: String] = [:]
    let ear = SecondEar(folder: URL(fileURLWithPath: folder), model: model, locale: "zh-CN", queue: queue,
                        state: { states.append($0); more.signal() }, answered: { answers[$0] = $1; more.signal() })!
    func ask(_ id: Int, _ what: Float, _ count: Int = 16000) -> Bool { queue.sync { ear.ask(id, [what] + [Float](repeating: 0, count: count - 1)) } }
    func wait() { if more.wait(timeout: .now() + 15) == .timedOut { print("  nothing came"); failures += 1 } }
    let early = ask(1, 1)
    wait(); expect(queue.sync { states } == [true] && !early, "it is not asked before it is ready")
    expect(ask(2, 1, 480_000), "it is asked"); wait()
    expect(queue.sync { answers } == [2: "heard 480000 zh"], "half a minute of sound arrives whole, with the language")
    expect(ask(3, 6), "and again"); wait()
    expect(queue.sync { answers[3] } == "开发 \"a\\b\"", "his script, and every sign survives")
    for id in 20...22 { _ = ask(id, 10); wait() }
    expect(queue.sync { (20...22).allSatisfy { answers[$0] == "" } }, "half a character is no answer, and the next sentence is asked about again")
    _ = ask(12, 11); wait()
    expect(queue.sync { states == [true] && answers[12]?.count == 8000 && answers[12]!.hasPrefix("one two aaa") },
           "it can say once that it is ready, and a text is one line of a length that can be")
    _ = ask(13, 12); wait(); expect(queue.sync { answers[13] } == "pay it", "nothing he cannot see is taken for his words")
    _ = ask(14, 13); wait(); expect(queue.sync { answers[14]?.unicodeScalars.count ?? 0 } == 8000, "marks on a letter count too")
    _ = ask(4, 2); wait(); print("tried \(queue.sync { answers[4] } ?? "")")
    if CommandLine.arguments.contains("--leave") { _ = ask(5, 4); usleep(300_000); print("leaving"); fflush(stdout); _exit(0) }
    _ = ask(5, 9); wait(); expect(queue.sync { answers[5] } == "still the ear", "it cannot become another program")
    let first = ask(6, 8), second = ask(7, 1), third = ask(8, 1)
    expect(first && second && !third, "no more than two wait for it")
    wait(); wait(); expect(queue.sync { answers[6] == "slow" && answers[7] != nil && answers[8] == nil }, "both are answered")
    _ = ask(9, 3); _ = ask(10, 1, 1_600_000)
    wait(); usleep(300_000)
    expect(queue.sync { states } == [true, false] && !ask(11, 1), "it fell, that is said once, and this process goes on")
}

func flood(_ folder: String, _ model: String, _ what: Float) {
    SecondEar.memory = 0
    let queue = DispatchQueue(label: "checks"), more = DispatchSemaphore(value: 0)
    var states: [Bool] = [], answers = 0
    let ear = SecondEar(folder: URL(fileURLWithPath: folder), model: model, locale: "en-US", queue: queue,
                        state: { states.append($0); more.signal() }, answered: { _, _ in answers += 1 })!
    _ = more.wait(timeout: .now() + 15)
    expect(queue.sync { ear.ask(1, [what]) }, "asked"); _ = more.wait(timeout: .now() + 15)
    expect(queue.sync { states } == [true, false] && answers == 0, "an ear that talks without end is let go")
    var used = rusage(); getrusage(RUSAGE_SELF, &used)
    expect(used.ru_maxrss < 200 << 20, "and has not filled this process"); print("  \(used.ru_maxrss >> 20) MB at most")
}

@main struct Checks {
    static func main() {
        let a = CommandLine.arguments
        switch a[1] {
        case "rules": keptChecks(); laterChecks(); waitedChecks()
        case "hangs": hangs(a[2], a[3])
        case "live": live(a[2], a[3])
        case "flood": flood(a[2], a[3], Float(a[4])!)
        case "small":
            SecondEar.memory = .max
            expect(SecondEar(folder: URL(fileURLWithPath: a[2]), model: a[3], locale: "en", queue: .main, state: { _ in }, answered: { _, _ in }) == nil,
                   "on a Mac with too little memory it is not started")
        default: exit(2)
        }
        done()
    }
}
