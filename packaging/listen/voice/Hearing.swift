// What the ear may pass on: which sound goes to the recogniser, which request's words still count, and when his level
// is reported. It knows nothing of the microphone or the recogniser, so its checks run it without them
// (tests/server/voice). Its owner keeps it under a lock.
import Foundation

struct Hearing {
    /// Without echo removal the ear stays closed this long after Arslan's sound: the output is still on its way and the
    /// room still rings, and the end of Arslan's last word must not become his message. To be measured on his Mac.
    static let tail = 0.5

    /// From this level on a tenth of a second counts as his voice, as in the shell (`VOICE_PEAK_THRESHOLD`, endpoint.rs).
    static let voice: Float = 0.04

    struct Verdict {
        /// The sound goes to the open request.
        var passes = false
        /// The open request was dropped with all it holds: its words no longer count, and a fresh one is to be armed.
        var drops = false
        /// A tenth of a second is over: `his` is how loud he was in it, nil if he was not listened to.
        var due = false, his: Float?
    }

    /// Echo removal works.
    var cleaned = true
    private var muted = false, ended = false, current = 0
    private var closed = false, tailLeft = 0.0           // because of Arslan's own sound
    private var window = 0.0, loudest: Float?

    /// A fresh request; the ones before it no longer count.
    mutating func renew() -> Int { current += 1; ended = false; return current }

    /// Whether the words of this request may be reported.
    func counts(_ id: Int) -> Bool { id == current }

    /// Whether sound may be added to this request now.
    func accepts(_ id: Int) -> Bool { id == current && !ended && !muted }

    /// The open request gets no more sound. False if it had ended already.
    mutating func end() -> Bool { defer { ended = true }; return !ended }

    /// True if the open request was dropped: what was half said must not turn up in the first sentence after a mute. A
    /// sentence that had ended is whole, and its words are still on their way: it stays.
    mutating func setMuted(_ m: Bool) -> Bool {
        let drops = m && !muted && !ended
        muted = m
        if drops { current += 1 }
        return drops
    }

    /// One buffer of sound. `sounding`: Arslan can be heard in the room.
    mutating func take(peak: Float, seconds: Double, sounding: Bool) -> Verdict {
        var v = Verdict()
        if cleaned { closed = false; tailLeft = 0 } else {
            let was = closed
            closed = sounding || tailLeft > 0
            tailLeft = sounding ? Hearing.tail : max(0, tailLeft - seconds)
            // Only at the start: nothing is added while the ear is closed, so there is nothing to drop when it opens.
            // And, as at a mute, not a sentence that had ended.
            v.drops = closed && !was && !ended
            if v.drops { current += 1 }
        }
        v.passes = !muted && !closed
        if v.passes { loudest = max(loudest ?? 0, peak) }
        window += seconds
        if window >= 0.0999 { v.due = true; v.his = loudest; window = 0; loudest = nil }
        return v
    }
}
