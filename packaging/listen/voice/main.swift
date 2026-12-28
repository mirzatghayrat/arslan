// arslan-voice: the ear and the mouth of a call. One process per call. It reports
// what it hears and plays what it is given; that a sentence has ended is decided in the shell (endpoint.rs).
//
// Both sides share one audio engine with Apple's voice processing on, which takes Arslan's own sound out of what the
// microphone hears. So the microphone stays open while Arslan speaks, and his words stop it here, with no round trip.
// What is played when, and what a stop drops, is in Mouth.swift; what the ear may pass on is in Hearing.swift;
// when the engine is opened again is in Openings.swift.
//
//   arslan-voice LOCALE [MODEL]
// With MODEL, a downloaded Transcribe 2, a second ear hears each finished sentence once more, and its text becomes the final one
// (SecondEar.swift, Later.swift). Without it, or when it does not answer in time, the text is the recogniser's.
//
// Recognition runs on this Mac or not at all: a language that cannot is an error, never Apple's servers. No sound is
// written to disk.
//
// Spawned INSIDE the app bundle for the same reason arslan-listen is: TCC reads the usage strings from the bundle's
// Info.plist and a child that lives there inherits them. Dies when stdin closes, so a force-quit cannot leave the
// microphone open.
//
// stdout, one JSON object per line:
//   {"t":"ready"}                              a recogniser request is armed; "still":true while the final text of the sentence
//                                              before it is still to come
//   {"t":"partial","text":"..."}
//   {"t":"final","text":"..."}                 a new request is armed at once, before or after it
//   {"t":"level","peak":0.12,"out":0.3}        about ten times a second: how loud he is, and Arslan. "peak" is left
//                                              out while he is not listened to
//   {"t":"speaking","n":7,"s":2}               sentence 2 of speech 7 begins to be heard
//   {"t":"quiet"}                              all that was given has been heard, and its end was said. It does not come
//                                              for a speech of which nothing was heard: then there is only "no-voice"
//   {"t":"stopped","n":7,"s":2,"dropped":8,"by":"voice"}   or "click". He heard speech 7 up to sentence 2, 0 if none
//                                              of it; the rest, up to and with speech 8, is dropped, also what still
//                                              arrives
//   {"t":"state","muted":true}
//   {"t":"state","hearing":false}              the audio device went away; true when it is open again
//   {"t":"state","voiceProcessing":false,...}  no echo removal: nothing is heard while Arslan speaks
//   {"t":"state","secondEar":true}             it hears with; false when it is gone for the rest of the call
//   {"t":"waited","ms":120,"took":310}         how long the last final text waited for it beyond the recogniser's, and how long
//                                              it took; no "took": it did not answer in time
//   {"t":"error","code":"...","msg":"..."}
//   {"t":"hangup","why":"locked"}              the Mac was locked or goes to sleep; the process ends with it
// stdin, one JSON object per line. The shell passes on only what the server says, so a number is taken as it comes: one
// far too high would drop every speech after it.
//   {"c":"end_utterance"}  {"c":"mute"}  {"c":"unmute"}
//   {"c":"say","n":7,"s":1,"text":"...","lang":"zh-CN"}       a sentence for the Mac's own voice
//   {"c":"sound","n":7,"s":1,"pcm":"<base64>","last":true}    a piece of a sentence: 24 kHz mono, 16-bit little-endian
//   {"c":"end","n":7}                                         after the last piece of the last sentence of speech 7
//   {"c":"stop"}                                              a click: drops all that Arslan was going to say
//   {"c":"stop","by":"reply"}                                 the server: drops what has arrived, he stopped it already
//   {"c":"stop","by":"reply","n":7}                           the server: speech 7 was taken back, and goes alone
//
// Measured (2026-09-03, docs/specs/2026-09-02-realtime-voice-v2-build.md §0.3):
//   - with voice processing on, inputNode's format is 48 kHz × 9 identical channels; the recogniser gets channel 0
//     resampled to 16 kHz mono. A converter asked to mix 9→1 produces garbage the recogniser calls silence.
//   - Speech callbacks arrive on the main queue: the main thread runs the run loop and nothing else.
//   - error 1110 "No speech detected" is how the recogniser says "the request has been silent a while"; re-arm, do
//     not report.
// Measured (2026-12-23): opening the microphone of a Bluetooth headset switches the headset to its call format, which
// stops the engine right after its start; and with some devices the output has to be connected in the input's rate.
import AppKit
import AVFoundation
import Foundation
import Speech

let outQueue = DispatchQueue(label: "arslan.voice.out")
func emit(_ obj: [String: Any]) {
    outQueue.sync {
        guard let d = try? JSONSerialization.data(withJSONObject: obj),
              let s = String(data: d, encoding: .utf8) else { return }
        print(s); fflush(stdout)
    }
}
func fail(_ code: String, _ msg: String) -> Never {
    emit(["t": "error", "code": code, "msg": msg]); _exit(1)    // at once: after a fault in the audio system nothing else may run
}

let localeId = CommandLine.arguments.dropFirst().first ?? "en-US"

// --- everything below runs on `work`, unless it says otherwise ---------------
let work = DispatchQueue(label: "arslan.voice.work")
let noInput = "arslan.voice.no-input"
final class Ear {
    let recognizer: SFSpeechRecognizer
    let mouth: Mouth
    private var engine = AVAudioEngine()
    private var changes: NSObjectProtocol?
    private var openings = Openings()           // on `work` only
    private var task: SFSpeechRecognitionTask?
    var second: SecondEar?                       // on `work` only
    private let later = Later(emit: emit, now: { ProcessInfo.processInfo.systemUptime },
                              after: { wait, then in work.asyncAfter(deadline: .now() + wait, execute: then) })
    private let mono16 = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false)!

    // Read by the audio thread too, so under `lock`. Nothing that can call back is called while it is held.
    private let lock = NSLock()
    private var hearing = Hearing()
    private var request: (id: Int, sound: SFSpeechAudioBufferRecognitionRequest)?
    private var kept: Kept?                     // nil without a second ear: then nothing is kept

    init(recognizer: SFSpeechRecognizer, mouth: Mouth) { self.recognizer = recognizer; self.mouth = mouth }

    // MARK: recognition

    /// Arm a fresh request. One that is still running is dropped with all it heard: only the current request reports.
    func arm() {
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        req.requiresOnDeviceRecognition = true
        lock.lock(); let id = hearing.renew(); request = (id, req); kept = second == nil ? nil : Kept(); lock.unlock()
        let old = task
        // The callback only hands over: it may run while `cancel()` is on the stack, and `work` keeps the order.
        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            let text = result?.bestTranscription.formattedString, final = result?.isFinal ?? false
            work.async { self?.heard(id, text, final, error as NSError?) }
        }
        old?.cancel()
        mouth.wordsOver()
        later.armed()
    }

    private func counts(_ id: Int) -> Bool { lock.lock(); defer { lock.unlock() }; return hearing.counts(id) }

    private func heard(_ id: Int, _ text: String?, _ final: Bool, _ failed: NSError?) {
        guard counts(id) else { return }
        if let text = text {
            if !final, text.contains(where: { $0.isLetter || $0.isNumber }) {
                mouth.wordsHeard()
                lock.lock(); kept?.heardWords(); lock.unlock()
            }
            guard final else { return later.partial(text) }
            askSecond(id)                       // unless it was asked when the sentence ended: this one ended by itself
            later.final(id, text)
            task = nil
            return arm()
        }
        guard let e = failed else { return }
        task = nil
        if e.code == 1110 { return arm() }
        emit(["t": "error", "code": "recognition-failed", "msg": e.localizedDescription])
        // Not at once: a recogniser that fails every time would otherwise spin.
        work.asyncAfter(deadline: .now() + 0.5) { if self.counts(id) { self.arm() } }
    }

    func endUtterance() {
        lock.lock(); let ends = hearing.end(), r = request; lock.unlock()
        guard ends, let r = r else { return }
        r.sound.endAudio()
        askSecond(r.id)
    }

    /// Asks the second ear about this sentence, once, beside the recogniser that is still finishing it.
    private func askSecond(_ id: Int) {
        lock.lock(); let sound = kept?.all; kept = nil; lock.unlock()
        guard let sound = sound, second?.ask(id, sound) == true else { return }
        later.asked(id, seconds: Double(sound.count) / Double(Kept.rate))
    }

    /// Before the first `arm`. The ear loads while the call goes on; until it is ready it is not asked.
    func startSecond(folder: URL, model: String) {
        // It ends with this process, of which there is one per call. A helper kept warm between calls would leave it running.
        second = SecondEar(folder: folder, model: model, locale: localeId, queue: work, state: { [weak self] works in
            emit(["t": "state", "secondEar": works])
            if !works { self?.second = nil; self?.later.alone() }
        }, answered: { [weak self] in self?.later.answered($0, $1) })
    }

    func setMuted(_ m: Bool) {
        lock.lock(); let drops = hearing.setMuted(m); lock.unlock()
        emit(["t": "state", "muted": m])
        if drops { arm() }
    }

    // MARK: the engine

    /// Opens the microphone and the speaker, again after each change of the device. Gives up only if it never opened.
    func open() {
        close()
        let this = openings.begin()
        do { try start(this.id, outputInInputRate: this.outputInInputRate) } catch {
            close()
            guard let wait = openings.failed() else {
                fail((error as NSError).domain == noInput ? "no-input" : "engine-failed", error.localizedDescription)
            }
            return again(after: wait)
        }
        let first = openings.opened(at: uptime)
        mouth.engineStarted()
        emit(["t": "state", "hearing": true])
        if first { arm() }
        watch(this.id)
    }

    /// An engine can stop without a notice, also long after its start; nothing would sound or be heard any more.
    private func watch(_ id: Int) {
        work.asyncAfter(deadline: .now() + 3) {
            guard self.openings.isLive(id) else { return }
            self.lost(self.openings.settled(id, running: self.engine.isRunning, at: self.uptime))
            if self.openings.isLive(id) { self.watch(id) }
        }
    }

    private var uptime: Double { ProcessInfo.processInfo.systemUptime }

    private func again(after wait: Double) { work.asyncAfter(deadline: .now() + wait) { self.open() } }

    /// Nothing, if the rules plan no opening.
    private func lost(_ wait: Double?) {
        guard let wait = wait else { return }
        emit(["t": "state", "hearing": false])
        close()
        again(after: wait)
    }

    private func close() {
        if let c = changes { NotificationCenter.default.removeObserver(c); changes = nil }
        mouth.engineLost()
        engine.stop()
    }

    private func start(_ id: Int, outputInInputRate: Bool) throws {
        engine = AVAudioEngine()
        let engine = self.engine, input = engine.inputNode
        var works = true
        do {
            try input.setVoiceProcessingEnabled(true)
            // Other programs are not turned down more than the system insists on.
            if #available(macOS 14.0, *) {
                input.voiceProcessingOtherAudioDuckingConfiguration = .init(enableAdvancedDucking: false, duckingLevel: .min)
            }
        } catch {
            works = false
            emit(["t": "state", "voiceProcessing": false, "reason": error.localizedDescription])
        }
        lock.lock(); hearing.cleaned = works; lock.unlock()
        let f = input.outputFormat(forBus: 0)
        guard f.sampleRate > 0, f.channelCount > 0,
              let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: f.sampleRate, channels: 1, interleaved: false),
              let converter = AVAudioConverter(from: mono, to: mono16) else {
            throw NSError(domain: noInput, code: 1, userInfo: [NSLocalizedDescriptionKey: "the system reports no usable audio input"])
        }
        mouth.connect(to: engine)
        if outputInInputRate { engine.connect(engine.mainMixerNode, to: engine.outputNode, format: mono) }
        // No format is named: one that no longer fits the device would raise. What comes is looked at instead.
        var fits = (mono, converter)
        input.installTap(onBus: 0, bufferSize: 1024, format: nil) { [weak self] b, _ in
            if b.format.sampleRate != fits.0.sampleRate {
                guard let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: b.format.sampleRate, channels: 1, interleaved: false),
                      let self = self, let converter = AVAudioConverter(from: mono, to: self.mono16) else { return }
                fits = (mono, converter)
            }
            self?.consume(b, fits.0, fits.1)
        }
        changes = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { [weak self] _ in
            work.async {
                guard let self = self else { return }
                self.lost(self.openings.changed(id, running: engine.isRunning, at: self.uptime))
            }
        }
        engine.prepare()
        try engine.start()
    }

    /// On the audio thread.
    private func consume(_ buffer: AVAudioPCMBuffer, _ mono: AVAudioFormat, _ converter: AVAudioConverter) {
        guard let ch = buffer.floatChannelData else { return }
        let n = Int(buffer.frameLength), step = buffer.stride
        var pk: Float = 0
        for i in 0..<n { pk = max(pk, abs(ch[0][i * step])) }
        lock.lock()
        let v = hearing.take(peak: pk, seconds: Double(n) / mono.sampleRate, sounding: mouth.isSounding), to = request
        lock.unlock()
        if v.drops { work.async { self.arm() } }
        if v.due {
            var line: [String: Any] = ["t": "level", "out": Double(mouth.takeLoudness())]
            if let his = v.his {
                line["peak"] = Double(his)
                if his >= Hearing.voice { work.async { self.mouth.voiceHeard() } }
            }
            emit(line)
        }
        guard v.passes, n > 0, let to = to else { return }
        // channel 0 only, then resample: never a 9→1 mix
        guard let one = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: AVAudioFrameCount(n)),
              let out = AVAudioPCMBuffer(pcmFormat: mono16, frameCapacity: AVAudioFrameCount(Double(n) * 16000 / mono.sampleRate) + 16) else { return }
        one.frameLength = AVAudioFrameCount(n)
        for i in 0..<n { one.floatChannelData![0][i] = ch[0][i * step] }
        var fed = false
        converter.convert(to: out, error: nil) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true; status.pointee = .haveData; return one
        }
        // Checked again right before: `endAudio` may have been called on it meanwhile, or a new one armed.
        lock.lock(); defer { lock.unlock() }
        guard out.frameLength > 0, hearing.accepts(to.id) else { return }
        to.sound.append(out)
        kept?.add(UnsafeBufferPointer(start: out.floatChannelData![0], count: Int(out.frameLength)))
    }
}

/// Wait for `sem`, but not forever: a prompt nobody ever answers looks like a hung helper from the outside, and
/// `voiceLine.ts` already has a sentence for it. A stop meanwhile ends the process from the reading thread.
func waitOrGiveUp(_ sem: DispatchSemaphore, limit: TimeInterval, code: String, what: String) {
    if sem.wait(timeout: .now() + limit) == .timedOut {
        fail(code, "no answer to the \(what) permission prompt after \(Int(limit))s")
    }
}

// --- commands, and the stop signal, on their own thread ----------------------
// 🔴 Started before anything is asked for or opened. While a permission prompt is on the screen the shell's stop, which
// is only ever "close stdin", must be read: otherwise a later click on Allow opens the microphone for a session that
// ended minutes ago. Never on `work`: `readLine()` blocks for the life of the process. A command that arrives while a
// prompt is on the screen waits on `work` and is then carried out.
var sharedEar: Ear?                                   // `work` only
Thread {
    while let line = readLine(strippingNewline: true) {
        guard let d = line.data(using: .utf8),
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              let c = o["c"] as? String else { continue }
        let n = o["n"] as? Int, s = o["s"] as? Int
        work.async {
            guard let ear = sharedEar else { return }
            switch c {
            case "end_utterance": ear.endUtterance()
            case "mute": ear.setMuted(true)
            case "unmute": ear.setMuted(false)
            case "stop":
                if let n = n { ear.mouth.takeBack(n: n) } else { ear.mouth.stop(by: o["by"] as? String == "reply" ? "reply" : "click") }
            case "end": if let n = n { ear.mouth.end(n: n) }
            case "say":
                if let n = n, let s = s, let text = o["text"] as? String {
                    ear.mouth.say(n: n, s: s, text: text, language: o["lang"] as? String ?? localeId)
                }
            case "sound":
                if let n = n, let s = s, let pcm = Data(base64Encoded: o["pcm"] as? String ?? "") {
                    ear.mouth.sound(n: n, s: s, pcm: pcm, last: o["last"] as? Bool ?? false)
                }
            default: break
            }
        }
    }
    // stdin closed: the shell is gone or the session ended. The process ends at once, whatever `work` is doing, and
    // the microphone and the sound end with it.
    _exit(0)
}.start()

/// The call does not go on over a Mac that is locked or asleep: he is not there, and it would hear whoever is.
func hangUpWhenLocked() {
    let session = CGSessionCopyCurrentDictionary() as? [String: Any]
    if session?["CGSSessionScreenIsLocked"] as? Bool == true { hangUp() }
    work.asyncAfter(deadline: .now() + 1) { hangUpWhenLocked() }
}
func hangUp() -> Never { emit(["t": "hangup", "why": "locked"]); _exit(0) }
let sleep = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: nil) { _ in hangUp() }

endInWords { fail("engine-failed", $0) }
work.async {
    // --- authorization (a refusal is a line, never silence) ---
    // Phase lines: a helper that is waiting on a permission prompt looks exactly
    // like a dead one from the outside. Say which it is.
    emit(["t": "state", "phase": "authorizing"])
    let authSem = DispatchSemaphore(value: 0)
    var speechAuth: SFSpeechRecognizerAuthorizationStatus = .notDetermined
    SFSpeechRecognizer.requestAuthorization { s in speechAuth = s; authSem.signal() }
    waitOrGiveUp(authSem, limit: 120, code: "speech-auth-timeout", what: "speech recognition")
    guard speechAuth == .authorized else { fail("speech-denied", "speech recognition is off for Arslan in System Settings") }
    let micSem = DispatchSemaphore(value: 0); var micOK = false
    AVCaptureDevice.requestAccess(for: .audio) { g in micOK = g; micSem.signal() }
    waitOrGiveUp(micSem, limit: 120, code: "mic-auth-timeout", what: "microphone")
    guard micOK else { fail("mic-denied", "the microphone is off for Arslan in System Settings") }

    guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeId)) else {
        fail("locale-unsupported", "no recognizer for \(localeId)")
    }
    guard recognizer.supportsOnDeviceRecognition else { fail("not-on-device", "\(localeId) cannot be recognised on this Mac alone") }
    guard recognizer.isAvailable else { fail("recognizer-unavailable", "the recognizer for \(localeId) is not available right now") }

    let ear = Ear(recognizer: recognizer, mouth: Mouth(queue: work, emit: emit))
    emit(["t": "state", "phase": "authorized"])
    sharedEar = ear
    hangUpWhenLocked()
    if let model = CommandLine.arguments.dropFirst(2).first, let me = Bundle.main.executableURL {
        ear.startSecond(folder: me.deletingLastPathComponent().appendingPathComponent("ear"), model: model)
    }
    ear.open()
}
RunLoop.main.run()
