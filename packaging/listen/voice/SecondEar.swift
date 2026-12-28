// The second ear: arslan-ear, a process of its own in a sandbox without network (packaging/listen/ear). It is asked about one
// finished sentence at a time. If it does not start, falls or hangs, the call goes on with the Mac's recogniser alone.
import Foundation

final class SecondEar {
    /// Less memory than this and it is not started: the model takes 2.4 GB of it. (First value.)
    static var memory: UInt64 = 16 << 30

    private let process = Process(), input = Pipe(), output = Pipe()
    private let writing = DispatchQueue(label: "arslan.voice.second-ear")    // a write may wait until the ear reads again
    private let queue: DispatchQueue, script: StringTransform?
    private let answered: (Int, String) -> Void, state: (Bool) -> Void
    private var ready = false, open: Set<Int> = []                           // on `queue`

    /// `state`: true when it can be asked, false when it is gone for good. Both callbacks come on `queue`.
    init?(folder: URL, model: String, locale: String, queue: DispatchQueue,
          state: @escaping (Bool) -> Void, answered: @escaping (Int, String) -> Void) {
        let folder = folder.path.real, model = model.real
        guard ProcessInfo.processInfo.physicalMemory >= SecondEar.memory,
              FileManager.default.isExecutableFile(atPath: folder + "/arslan-ear") else { return nil }
        self.queue = queue; self.answered = answered; self.state = state
        // It writes Chinese in either script; his is the one of the call's language.
        script = !locale.hasPrefix("zh") ? nil : ["TW", "HK", "MO", "Hant"].contains { locale.contains($0) }
            ? StringTransform("Hans-Hant") : StringTransform("Hant-Hans")
        process.executableURL = URL(fileURLWithPath: "/usr/bin/sandbox-exec")
        process.arguments = ["-D", "EAR=" + folder, "-D", "MODEL=" + model, "-f", folder + "/ear.sb",
                             folder + "/arslan-ear", model, String(locale.prefix(2))]
        process.environment = [:]
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        process.standardInput = input; process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return nil }
        _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)      // a fallen ear must not end the call
        Thread { [self] in read() }.start()
    }

    /// False if it cannot be asked now: still loading, gone, or behind.
    func ask(_ id: Int, _ sound: [Float]) -> Bool {
        guard ready, open.count < 2 else { return false }
        open.insert(id)
        writing.async { [input] in
            var all = Data(capacity: 8 + sound.count * 4)
            for n in [UInt32(id), UInt32(sound.count)] { withUnsafeBytes(of: n.littleEndian) { all.append(contentsOf: $0) } }
            sound.withUnsafeBytes { all.append(contentsOf: $0) }
            try? input.fileHandleForWriting.write(contentsOf: all)           // when it is gone, `read` says so
        }
        return true
    }

    private func read() {
        let from = output.fileHandleForReading
        var rest = Data()
        while case let more = from.availableData, !more.isEmpty {
            rest.append(more)
            while let end = rest.firstIndex(of: 10) {
                let text = String(decoding: rest[rest.startIndex..<end], as: UTF8.self)
                let line = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any]
                rest = Data(rest[(end + 1)...])
                if let line = line { queue.async { self.took(line) } }
            }
            if rest.count > 1 << 20 { break }                                // no line of its is that long
        }
        process.terminate()
        queue.async { self.ready = false; self.open = []; self.state(false) }
    }

    private func took(_ line: [String: Any]) {
        if line["ready"] as? Bool == true { if !ready { ready = true; state(true) }; return }
        guard let id = line["id"] as? Int, open.remove(id) != nil else { return }
        // Cleaned on this side of the pipe too: on one line, and no longer than two minutes of speech can be.
        var text = String((line["text"] as? String ?? "").components(separatedBy: .newlines).joined(separator: " ").prefix(8000))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if text.contains("\u{FFFD}") { text = "" }                               // half a character: something went wrong in it
        answered(id, script.flatMap { text.applyingTransform($0, reverse: false) } ?? text)
    }
}

private extension String {
    /// Without symbolic links, as the sandbox compares paths. Foundation leaves /tmp and /var as they are.
    var real: String {
        guard let r = realpath(self, nil) else { return self }
        defer { free(r) }
        return String(cString: r)
    }
}
