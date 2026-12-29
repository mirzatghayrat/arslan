// When the audio engine is opened again, and which way. It knows nothing of the engine, so its checks run it without one
// (tests/server/voice). The rule: of all that is reported about one engine, only the first loss plans an opening.
// Times are in seconds, of any clock that runs evenly.

import Foundation

private var lastWords: ((String) -> Void)?
/// The audio system raises where a device does not fit any more, which Swift cannot catch: the process ends. `say` is
/// called first, on the thread that raised, so that the call ends in words.
func endInWords(_ say: @escaping (String) -> Void) {
    lastWords = say
    NSSetUncaughtExceptionHandler { e in lastWords?(e.reason ?? e.name.rawValue) }
}

struct Openings {
    /// The engine that is open or being opened; nil from its loss until the next opening begins.
    private var live: Int?
    private var count = 0, tries = 0                     // tries: since an engine last ran for a while
    private var openedAt = 0.0, everOpen = false

    /// An opening begins. The two ways of connecting the output take turns, as neither suits every device.
    mutating func begin() -> (id: Int, outputInInputRate: Bool) {
        count += 1; tries += 1; live = count
        return (count, tries % 2 == 1)
    }

    /// It is open. True the first time ever.
    mutating func opened(at now: Double) -> Bool {
        defer { everOpen = true }
        openedAt = now
        return !everOpen
    }

    /// It could not be opened: the wait before the next opening, nil to give up, which only happens if none ever opened.
    mutating func failed() -> Double? {
        live = nil
        return !everOpen && tries >= 6 ? nil : wait
    }

    /// Engine `id` reports a change: the wait before the next opening, nil if none is to be planned.
    mutating func changed(_ id: Int, running: Bool, at now: Double) -> Double? {
        // An opening reports a change of its own; an engine that runs on through it needs nothing.
        guard id == live, !running || now - openedAt > 1 else { return nil }
        live = nil                                       // more notices of the same change are on their way
        return wait
    }

    /// Asked again and again while engine `id` is open: it may have stopped and nobody said so.
    mutating func settled(_ id: Int, running: Bool, at now: Double) -> Double? {
        guard id == live else { return nil }
        if running { tries = 0; return nil }
        return changed(id, running: false, at: now)
    }

    /// Whether engine `id` is still to be asked: a loss of it has not been reported yet.
    func isLive(_ id: Int) -> Bool { id == live }

    private var wait: Double { tries < 6 ? 0.4 : 3 }
}
