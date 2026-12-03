import Foundation
import XCTest
@testable import BridgeCore

/// Q1b (docs/plans/0164/Q1-quick-ask.md, "Frame names, fixed"): quick questions and new conversations from the
/// phone, paging the list, turning a quick question into a chat, the retired pocket (Q1 card, #4), and the phone's
/// send time.
final class QuickAskTests: XCTestCase {
    let t0 = Date(timeIntervalSince1970: 1_790_985_600)
    static let quickPhone = PhoneFilesTests.newPhone + ["quick"]
    static let id = "phone-0b0c1d2e-3f40-4152-8a6b-7c8d9e0fa1b2"
    static let other = "phone-1b0c1d2e-3f40-4152-8a6b-7c8d9e0fa1b2"
    static let quickPath = "/api/v1/phone/conversations/\(id)/quick"

    struct Pair {
        let mac: Mailbox, phone: Mailbox, channels: ClosingChannels, backend: FilesBackend, links: ConversationLinks
    }

    func pair(capabilities: [String]? = QuickAskTests.quickPhone) async throws -> Pair {
        let store = MemoryStore(), backend = FilesBackend(), channels = ClosingChannels()
        let mac = Mailbox(deviceID: "mac-1", signing: .init(), exchange: .init(), store: store)
        let phone = Mailbox(deviceID: "iphone-1", signing: .init(), exchange: .init(), store: store)
        mac.add(peer: Peer(deviceID: "iphone-1", signing: phone.signing.publicKey, exchange: phone.exchange.publicKey))
        phone.add(peer: Peer(deviceID: "mac-1", signing: mac.signing.publicKey, exchange: mac.exchange.publicKey))
        let links = ConversationLinks(channels: channels, mailbox: mac, backend: backend)
        if let capabilities {
            try await phone.send(type: "hello", body: ["app_version": "1", "protocol_version": 1, "capabilities": capabilities], to: "mac-1")
            for received in try await mac.receive() { await links.handle(received, now: t0) }
            _ = try await phone.receive()
        }
        backend.asked = []
        return Pair(mac: mac, phone: phone, channels: channels, backend: backend, links: links)
    }

    @discardableResult
    func run(_ p: Pair) async throws -> [Received] {
        let got = try await p.mac.receive()
        for received in got { await p.links.handle(received, now: t0) }
        return got
    }

    func body(_ r: Received) -> [String: Any] { r.envelope["body"] as? [String: Any] ?? [:] }

    func heard(_ p: Pair) async throws -> [Received] { try await p.phone.receive().filter { $0.type != "ack" } }

    func errors(_ got: [Received]) -> [(code: String?, related: String?)] {
        got.filter { $0.type == "error" }.map { (body($0)["code"] as? String, body($0)["related_id"] as? String) }
    }

    func send(_ p: Pair, _ body: [String: Any]) async throws -> String {
        try await p.phone.send(type: "chat.send", body: body, to: "mac-1").id
    }

    func quick(_ text: String, client: String, id: String = QuickAskTests.id) -> [String: Any] {
        ["new_conversation_id": id, "conversation_kind": "quick", "text": text, "attachments": [], "client_msg_id": client]
    }

    func words(_ p: Pair, _ conversation: String) -> [String?] {
        p.channels.opened[conversation]?.sent.map { $0["content"] as? String } ?? []
    }

    // ------------------------------------------------------------------ hello

    func testTheMacSaysItTakesNewConversationsAndQuickQuestions() async throws {
        let p = try await pair(capabilities: nil)
        try await p.phone.send(type: "hello", body: ["app_version": "1", "protocol_version": 1, "capabilities": []], to: "mac-1")
        try await run(p)
        let got = try await heard(p)
        let hello = try XCTUnwrap(got.first { $0.type == "hello" })
        XCTAssertTrue(Set(body(hello)["capabilities"] as? [String] ?? []).isSuperset(of: ["new_conversation", "quick"]))
    }

    // ------------------------------------------------------------------ chat.send

    func testANewQuickQuestionIsStoredFirstThenItsWordsGoToItsOwnConversation() async throws {
        let p = try await pair()
        p.backend.answers["POST " + Self.quickPath] = .success(["conversation_id": Self.id, "kind": "quick"])
        _ = try await send(p, quick("ramen near me?", client: "c1"))
        _ = try await send(p, quick("ramen near me?", client: "c1"))         // the phone's retry
        try await run(p)
        XCTAssertEqual(p.backend.posted.map(\.0), [Self.quickPath], "stored once")
        XCTAssertEqual(words(p, Self.id), ["ramen near me?"], "the same client_msg_id runs once")
        XCTAssertNil(p.channels.opened[ConversationLinks.pocket], "never the pocket")
    }

    func testWhenTheMacCannotStoreItTheWordsNeverReachArslan() async throws {
        for code in ["conversation_exists", "mac_busy", "bad_request"] {
            let p = try await pair()
            p.backend.answers["POST " + Self.quickPath] = .failure(.code(code))
            let sent = try await send(p, quick("ramen near me?", client: "c1"))
            try await run(p)
            XCTAssertTrue(p.channels.opened.values.allSatisfy { $0.sent.isEmpty }, "\(code): nothing went to Arslan")
            let refused = errors(try await heard(p))
            XCTAssertEqual(refused.map(\.code), [code])
            XCTAssertEqual(refused.map(\.related), [sent])
        }
    }

    func testRequestsTheMacCannotReadAreRefusedBeforeAnythingIsStoredOrSent() async throws {
        let p = try await pair()
        let cases: [[String: Any]] = [
            ["conversation_kind": "quick", "text": "a", "attachments": [], "client_msg_id": "b1"],     // a kind with no new id
            quick("b", client: "b2").merging(["conversation_kind": "sub"]) { $1 },                     // a kind there is not
            quick("c", client: "b3", id: "phone-123"),                                                 // not phone-<uuid>
            quick("d", client: "b4", id: "phone-0B0C1D2E-3F40-4152-8A6B-7C8D9E0FA1B2"),                 // not lowercase
            quick("e", client: "b5", id: "c-42"),
            quick("f", client: "b6").merging(["conversation_id": "c-42"]) { $1 },                      // two different ids
            quick("g", client: "b7", id: Self.id + "\n"),                                              // a line break after it
            quick("h", client: "b8", id: Self.id + "\r\n"),
            quick("i", client: "b9", id: Self.id + "\u{2028}"),
            quick("j", client: "b10", id: "x" + Self.id),                                              // something before it
            quick("k", client: "b11", id: "\n" + Self.id),
            quick("l", client: "b12", id: "phone-0b0c1d2e-3f40-1152-8a6b-7c8d9e0fa1b2"),               // a v1 UUID
            quick("m", client: "b13", id: "phone-0b0c1d2e-3f40-4152-7a6b-7c8d9e0fa1b2"),               // not the RFC variant
        ]
        var ids: [String] = []
        for c in cases { ids.append(try await send(p, c)) }
        try await run(p)
        XCTAssertTrue(p.backend.posted.isEmpty && p.backend.asked.isEmpty, "nothing stored or looked up")
        XCTAssertTrue(p.channels.opened.values.allSatisfy { $0.sent.isEmpty }, "nothing sent")
        let refused = errors(try await heard(p))
        XCTAssertEqual(refused.map(\.code), Array(repeating: "bad_request", count: cases.count))
        XCTAssertEqual(refused.map(\.related), ids)
    }

    func testTheSameIDTwiceIsOneConversation() async throws {
        let p = try await pair()
        p.backend.answers["POST " + Self.quickPath] = .success(["conversation_id": Self.id, "kind": "quick"])
        _ = try await send(p, quick("ramen?", client: "d1").merging(["conversation_id": Self.id]) { $1 })
        try await run(p)
        XCTAssertEqual(words(p, Self.id), ["ramen?"])
    }

    /// #486 review G1 (the user, 2026-10-29): an ordinary new conversation is stored as `chat` first, in the one
    /// call that also checks it is still empty, as a quick one is; no history lookup.
    func testANewOrdinaryConversationIsStoredAsChatFirstThenItsWordsGoToItsOwnConversation() async throws {
        let p = try await pair()
        let chat = "/api/v1/phone/conversations/\(Self.id)/chat", taken = "/api/v1/phone/conversations/\(Self.other)/chat"
        p.backend.answers["POST " + chat] = .success(["conversation_id": Self.id, "kind": "chat"])
        p.backend.answers["POST " + taken] = .failure(.code("conversation_exists"))
        let first: [String: Any] = ["new_conversation_id": Self.id, "text": "plan a trip", "attachments": [], "client_msg_id": "n1"]
        _ = try await send(p, first)
        _ = try await send(p, first)                                           // the phone's retry
        let refused = try await send(p, ["new_conversation_id": Self.other, "text": "hello", "attachments": [], "client_msg_id": "n2"])
        try await run(p)
        XCTAssertEqual(p.backend.posted.map(\.0), [chat, taken], "stored once, never as quick")
        XCTAssertTrue(p.backend.asked.isEmpty, "no history lookup")
        XCTAssertEqual(words(p, Self.id), ["plan a trip"], "the same client_msg_id runs once")
        XCTAssertEqual(words(p, Self.other), [], "never into one that has messages or is a quick question")
        let got = errors(try await heard(p))
        XCTAssertEqual(got.map(\.code), ["conversation_exists"])
        XCTAssertEqual(got.map(\.related), [refused])
    }

    /// ①iOS's case: Q1c reads conversation_exists as "it got there", so a conversation the Mac stored whose words did
    /// not get through must run on the retry (same id, kind and client_msg_id), stored again while still empty.
    func testAStoredConversationWhoseWordsDidNotGetThroughRunsOnTheRetry() async throws {
        for kind in ["quick", nil] as [String?] {
            let p = try await pair()
            let path = "/api/v1/phone/conversations/\(Self.id)/" + (kind ?? "chat")
            p.backend.answers["POST " + path] = .success(["conversation_id": Self.id, "kind": kind ?? "chat"])
            _ = p.channels.open(conversationID: Self.id) { _ in }
            p.channels.opened[Self.id]?.failures = 1                          // the socket was not up yet
            var body: [String: Any] = ["new_conversation_id": Self.id, "text": "ramen near me?", "attachments": [],
                                       "client_msg_id": "c1"]
            if let kind { body["conversation_kind"] = kind }
            let first = try await send(p, body)
            try await run(p)
            _ = try await send(p, body)
            try await run(p)
            XCTAssertEqual(p.backend.posted.map(\.0), [path, path], "\(kind ?? "chat"): stored again, still empty")
            XCTAssertEqual(words(p, Self.id), ["ramen near me?"], "\(kind ?? "chat"): the retry runs, once")
            let got = errors(try await heard(p))
            XCTAssertEqual(got.map(\.code), ["mac_busy"])
            XCTAssertEqual(got.map(\.related), [first])
        }
    }

    func testWhenTheMacCannotStoreAnOrdinaryOneItsWordsNeverReachArslan() async throws {
        for code in ["conversation_exists", "mac_busy", "bad_request"] {
            let p = try await pair()
            p.backend.answers["POST /api/v1/phone/conversations/\(Self.id)/chat"] = .failure(.code(code))
            let sent = try await send(p, ["new_conversation_id": Self.id, "text": "plan a trip", "attachments": [], "client_msg_id": "n1"])
            try await run(p)
            XCTAssertTrue(p.channels.opened.values.allSatisfy { $0.sent.isEmpty }, "\(code): nothing went to Arslan")
            let got = errors(try await heard(p))
            XCTAssertEqual(got.map(\.code), [code])
            XCTAssertEqual(got.map(\.related), [sent])
        }
    }

    func testThePhonesSendTimeGoesWithItsWords() async throws {
        let p = try await pair()
        _ = try await send(p, ["conversation_id": "c-1", "text": "hi", "attachments": [], "client_msg_id": "s1"])
        let got = try await run(p)
        let ts = try XCTUnwrap(got.first { $0.type == "chat.send" }?.envelope["ts"] as? String)
        XCTAssertEqual(p.channels.opened["c-1"]?.sent.first?["sent_at"] as? String, ts,
                       "INB2's presence check reads it (server/services/presence.py)")
    }

    // ------------------------------------------------------------------ the list

    func testTheListPassesKindAndBeforeAndBringsBackHasMore() async throws {
        let p = try await pair()
        let before = "2026-10-29T10:00:00+05:00"
        let path = "/api/v1/phone/conversations?limit=20&kind=quick&before=2026-10-29T10%3A00%3A00%2B05%3A00"
        p.backend.answers[path] = .success(["conversations": [["id": Self.id, "title": "Ramen", "updated_at": before, "kind": "quick"]],
                                            "has_more": true])
        try await p.phone.send(type: "conversations.list", body: ["limit": 20, "kind": "quick", "before": before], to: "mac-1")
        let unknown = try await p.phone.send(type: "conversations.list", body: ["limit": 20, "kind": "sub"], to: "mac-1").id
        try await run(p)
        XCTAssertEqual(p.backend.asked.first, path, "a + in the time must not reach the server as a space")
        XCTAssertFalse(p.backend.asked.contains { $0.contains("kind=sub") })
        let got = try await heard(p)
        let result = try XCTUnwrap(got.first { $0.type == "conversations.result" })
        XCTAssertEqual(body(result)["has_more"] as? Bool, true)
        XCTAssertEqual(errors(got).map(\.code), ["bad_request"])
        XCTAssertEqual(errors(got).map(\.related), [unknown])
    }

    // ------------------------------------------------------------------ conversation.update

    func testAQuickQuestionTurnsIntoAChat() async throws {
        let p = try await pair()
        let path = "/api/v1/phone/conversations/\(Self.id)/update"
        p.backend.answers["POST " + path] = .success(["conversation_id": Self.id, "kind": "chat"])
        p.backend.answers["POST /api/v1/phone/conversations/c-gone/update"] = .failure(.code("not_found"))
        p.backend.answers["POST /api/v1/phone/conversations/c-busy/update"] = .failure(.code("mac_busy"))
        try await p.phone.send(type: "conversation.update", body: ["conversation_id": Self.id, "kind": "chat"], to: "mac-1")
        var refused: [String] = []
        for b: [String: Any] in [["conversation_id": "c-gone", "kind": "chat"], ["conversation_id": "c-busy", "kind": "chat"],
                                 ["conversation_id": Self.id, "kind": "quick"], ["kind": "chat"]] {
            refused.append(try await p.phone.send(type: "conversation.update", body: b, to: "mac-1").id)
        }
        try await run(p)
        XCTAssertEqual(p.backend.posted.map(\.0), [path, "/api/v1/phone/conversations/c-gone/update",
                                                   "/api/v1/phone/conversations/c-busy/update"])
        XCTAssertEqual(p.backend.posted.first?.1 as? [String: String], ["kind": "chat"])
        let got = try await heard(p)
        let updated = try XCTUnwrap(got.first { $0.type == "conversation.updated" })
        XCTAssertEqual(body(updated)["conversation_id"] as? String, Self.id)
        XCTAssertEqual(body(updated)["kind"] as? String, "chat")
        XCTAssertEqual(errors(got).map(\.code), ["not_found", "mac_busy", "bad_request", "malformed"])
        XCTAssertEqual(errors(got).map(\.related), refused)
    }

    // ------------------------------------------------------------------ the retired pocket (Q1 card, #4)

    /// Builds up to 27 still send Share-sheet drafts with no id, and every older frame named the pocket. Each is
    /// answered `not_found`, an error the phone already shows, and nothing reaches the Mac: no call, no link.
    func testEveryFrameThatNamesThePocketIsNotFoundAndNothingReachesTheMac() async throws {
        let p = try await pair(capabilities: PhoneFilesTests.newPhone)
        let pocket = ConversationLinks.pocket
        let frames: [(String, [String: Any])] = [
            ("chat.send", ["conversation_id": pocket, "text": "a", "attachments": [], "client_msg_id": "p1"]),
            ("chat.send", ["text": "a Share-sheet draft", "attachments": [], "client_msg_id": "p2"]),      // no id
            ("chat.history", ["conversation_id": pocket, "limit": 50]),
            ("chat.history", ["limit": 50]),                                                               // no id
            ("conversation.delete", ["conversation_id": pocket]),
            ("conversation.update", ["conversation_id": pocket, "kind": "chat"]),
            ("task.stop", ["job_id": "job-1", "conversation_id": pocket]),
        ]
        var ids: [String] = []
        for (type, body) in frames { ids.append(try await p.phone.send(type: type, body: body, to: "mac-1").id) }
        try await run(p)
        let refused = errors(try await heard(p))
        XCTAssertEqual(refused.map(\.code), Array(repeating: "not_found", count: frames.count))
        XCTAssertEqual(refused.map(\.related), ids)
        XCTAssertTrue(p.backend.asked.isEmpty && p.backend.posted.isEmpty && p.backend.deleted.isEmpty, "no call to the Mac")
        XCTAssertTrue(p.channels.opened.isEmpty, "never linked")
    }

    /// The Mac lists the conversations it keeps live by recency, the pocket included when the window used it last.
    /// It stays unlinked, so a turn in it on the Mac puts nothing on the wire for any phone.
    func testThePocketIsNeverLinkedEvenWhenTheMacListsItLive() async throws {
        let p = try await pair(capabilities: nil)
        p.backend.answers["/api/v1/phone/live?limit=\(ConversationLinks.liveCount)"] = .success(["conversation_ids": [ConversationLinks.pocket, "trip"]])
        try await p.phone.send(type: "hello", body: ["app_version": "1", "protocol_version": 1, "capabilities": Self.quickPhone], to: "mac-1")
        try await run(p)
        XCTAssertEqual(Set(p.channels.opened.keys), ["trip"])
        let said = try await heard(p)
        XCTAssertEqual(said.map(\.type), ["hello"])
    }

    /// A run id is a number, so a phone can name a run it was never sent, a turn typed in the pocket on the Mac
    /// included (#525 review, F1). One whose result names the pocket is not there, and its files' ids go nowhere.
    func testARunInThePocketIsNotFound() async throws {
        let p = try await pair()
        p.backend.answers["/api/v1/phone/runs/88"] = .success(["run_id": 88, "conversation_id": ConversationLinks.pocket,
                                                              "title": "typed in the pocket on the Mac",
                                                              "files": [["id": "run_88_0123456789abcdef_a.md"]]])
        p.backend.answers["/api/v1/phone/runs/87"] = .success(["run_id": 87, "conversation_id": "task-ab12", "title": "Q3"])
        p.backend.answers["/api/v1/phone/runs/89"] = .success(["run_id": 89, "title": "no conversation named"])   // fails closed
        let refused = try await p.phone.send(type: "run.get", body: ["run_id": 88], to: "mac-1").id
        try await p.phone.send(type: "run.get", body: ["run_id": 87], to: "mac-1")
        let unnamed = try await p.phone.send(type: "run.get", body: ["run_id": 89], to: "mac-1").id
        try await run(p)
        let got = try await heard(p)
        XCTAssertEqual(got.map(\.type), ["error", "run.result", "error"])
        XCTAssertEqual(errors(got).map(\.code), ["not_found", "not_found"])
        XCTAssertEqual(errors(got).map(\.related), [refused, unnamed])
        XCTAssertEqual(body(got[1])["run_id"] as? Int, 87)
    }

    // ------------------------------------------------------------------ a sub-session (SUB3's open end, #767)

    static let child = "sub-4f1c2a9e-0d3b-4c6a-9e21-7b5d8c3f0a14"

    static func probe(_ id: String) -> String { "/api/v1/phone/conversations/\(id)/history?limit=1" }

    /// A phone never opens a sub-session. A chat.send or task.stop naming one is answered `not_found`, as an unknown
    /// conversation is, and nothing about it is linked or sent: the Mac's own history read refuses it, and the
    /// Bridge links a conversation a phone names only once that read answers.
    func testAChatSendOrTaskStopNamingASubSessionIsNotFoundAndNeverLinked() async throws {
        let p = try await pair()
        let child = Self.child
        p.backend.answers[Self.probe(child)] = .failure(.code("not_found"))           // server/api/phone.py, _off_the_phone
        p.backend.answers[Self.probe("trip")] = .success(["conversation_id": "trip", "messages": []])
        p.backend.answers["POST /api/v1/phone/tasks/job-2/stop"] = .success(["job_id": "job-2", "stopped": true])
        let sent = try await send(p, ["conversation_id": child, "text": "a", "attachments": [], "client_msg_id": "s1"])
        let stopped = try await p.phone.send(type: "task.stop", body: ["job_id": "job-1", "conversation_id": child], to: "mac-1").id
        _ = try await send(p, ["conversation_id": "trip", "text": "plan it", "attachments": [], "client_msg_id": "s2"])
        _ = try await send(p, ["conversation_id": "trip", "text": "and again", "attachments": [], "client_msg_id": "s3"])
        try await p.phone.send(type: "task.stop", body: ["job_id": "job-2", "conversation_id": "trip"], to: "mac-1")
        try await run(p)
        let got = try await heard(p)
        XCTAssertEqual(errors(got).map(\.code), ["not_found", "not_found"])
        XCTAssertEqual(errors(got).map(\.related), [sent, stopped])
        XCTAssertEqual(got.filter { $0.type == "error" }.map { body($0)["message"] as? String },
                       Array(repeating: ConversationLinks.message("not_found"), count: 2), "the words an unknown one gets")
        XCTAssertNil(p.channels.opened[child], "never linked")
        XCTAssertEqual(p.channels.openCount, 1)
        XCTAssertEqual(words(p, "trip"), ["plan it", "and again"], "an ordinary conversation links as before")
        XCTAssertEqual(p.backend.posted.map(\.0), ["/api/v1/phone/tasks/job-2/stop"], "nothing stopped in the sub-session")
        XCTAssertEqual(p.backend.asked, [Self.probe(child), Self.probe(child), Self.probe("trip")],
                       "read once before a link opens, not again while it is open")
    }

    /// Fails closed, and tells a refusal from no answer: when the Mac's read isn't the server's refusal (`not_found`),
    /// the Mac didn't answer for the conversation. The phone hears `mac_busy`, as it did before this check, not that
    /// its conversation is gone; nothing is linked and no stop is posted.
    func testAReadTheMacDoesNotAnswerIsBusyAndNeverLinked() async throws {
        let p = try await pair()
        let unanswered: [(String, String)] = [("c-busy", "mac_busy"), ("c-404", "file_unavailable"), ("c-bad", "malformed"),
                                              ("c-400", "bad_request"), ("c-409", "conversation_exists"), ("c-413", "too_large")]
        for (id, code) in unanswered { p.backend.answers[Self.probe(id)] = .failure(.code(code)) }
        for (id, _) in unanswered {
            _ = try await send(p, ["conversation_id": id, "text": "a", "attachments": [], "client_msg_id": id])
        }
        try await p.phone.send(type: "task.stop", body: ["job_id": "job-1", "conversation_id": "c-busy"], to: "mac-1")
        try await run(p)
        let got = try await heard(p)
        XCTAssertEqual(errors(got).map(\.code), Array(repeating: "mac_busy", count: unanswered.count + 1))
        XCTAssertEqual(got.filter { $0.type == "error" }.map { body($0)["message"] as? String },
                       Array(repeating: ConversationLinks.message("mac_busy"), count: unanswered.count + 1))
        XCTAssertTrue(p.channels.opened.isEmpty, "never linked")
        XCTAssertTrue(p.backend.posted.isEmpty, "no stop reached the Mac")
    }

    /// A Bridge on the real HTTP client, answered by `StubBackend` (or nothing, on `port`).
    func localPair(port: Int = StubBackend.port) -> (mac: Mailbox, phone: Mailbox, channels: ClosingChannels, links: ConversationLinks) {
        let store = MemoryStore(), channels = ClosingChannels()
        let mac = Mailbox(deviceID: "mac-1", signing: .init(), exchange: .init(), store: store)
        let phone = Mailbox(deviceID: "iphone-1", signing: .init(), exchange: .init(), store: store)
        mac.add(peer: Peer(deviceID: "iphone-1", signing: phone.signing.publicKey, exchange: phone.exchange.publicKey))
        phone.add(peer: Peer(deviceID: "mac-1", signing: mac.signing.publicKey, exchange: mac.exchange.publicKey))
        let links = ConversationLinks(channels: channels, mailbox: mac, backend: LocalBackend(port: port, token: "t"))
        return (mac, phone, channels, links)
    }

    /// Through the Bridge's real HTTP client: only the backend's 404 `not_found` (a sub-session) is a refusal and
    /// answers `not_found`. Any other status, 4xx included, isn't the Mac answering for the conversation: `mac_busy`.
    /// Neither links; a 200 does.
    func testOnlyTheBackendsNotFoundIsARefusalAndOnlyA200Links() async throws {
        URLProtocol.registerClass(StubBackend.self)
        defer { URLProtocol.unregisterClass(StubBackend.self) }
        let (mac, phone, channels, links) = localPair()
        let cases = [(404, #"{"detail": "not_found"}"#, Self.child), (404, "{}", "c-404"), (404, #"{"detail": "file_unavailable"}"#, "c-file"),
                     (400, #"{"detail": "bad_request"}"#, "c-400"), (409, "{}", "c-409"), (422, "{}", "c-422"), (500, "{}", "c-500"),
                     (503, "<html>", "c-503"), (200, #"{"conversation_id": "trip", "messages": []}"#, "trip")]
        for (status, answer, id) in cases {
            StubBackend.answer = (status, answer)
            try await phone.send(type: "chat.send", body: ["conversation_id": id, "text": "a", "attachments": [], "client_msg_id": id],
                                 to: "mac-1")
            for received in try await mac.receive() { await links.handle(received, now: t0) }
        }
        let got = try await phone.receive().filter { $0.type != "ack" }
        XCTAssertEqual(errors(got).map(\.code), ["not_found"] + Array(repeating: "mac_busy", count: cases.count - 2))
        XCTAssertEqual(Set(channels.opened.keys), ["trip"])
        XCTAssertEqual(words(Pair(mac: mac, phone: phone, channels: channels, backend: FilesBackend(), links: links), "trip"), ["a"])
    }

    /// No answer at all: the backend is down (a closed port, for real), or the read times out or loses its
    /// connection. The phone's chat.send and task.stop each hear `mac_busy`; nothing is linked and no stop is posted.
    func testWhenTheBackendIsDownOrTimesOutNothingIsLinkedOrStopped() async throws {
        func ask(_ p: (mac: Mailbox, phone: Mailbox, channels: ClosingChannels, links: ConversationLinks),
                 _ id: String) async throws -> [Received] {
            try await p.phone.send(type: "chat.send", body: ["conversation_id": id, "text": "a", "attachments": [], "client_msg_id": id],
                                   to: "mac-1")
            try await p.phone.send(type: "task.stop", body: ["job_id": "job-1", "conversation_id": id], to: "mac-1")
            for received in try await p.mac.receive() { await p.links.handle(received, now: t0) }
            return try await p.phone.receive().filter { $0.type != "ack" }
        }
        // Down: nothing listens on port 1 and no stub answers it, so the connection is refused.
        let down = localPair(port: 1)
        let heardDown = try await ask(down, "c-down")
        XCTAssertEqual(errors(heardDown).map(\.code), ["mac_busy", "mac_busy"], "the backend is down")
        XCTAssertTrue(down.channels.opened.isEmpty, "down: never linked")

        URLProtocol.registerClass(StubBackend.self)
        defer { URLProtocol.unregisterClass(StubBackend.self); StubBackend.failure = nil }
        for failure in [URLError(.timedOut), URLError(.networkConnectionLost), URLError(.cannotConnectToHost)] {
            StubBackend.failure = failure
            StubBackend.requests.reset()
            let p = localPair()
            let heardQuiet = try await ask(p, "c-quiet")
            XCTAssertEqual(errors(heardQuiet).map(\.code), ["mac_busy", "mac_busy"], "\(failure.code)")
            XCTAssertTrue(p.channels.opened.isEmpty, "\(failure.code): never linked")
            XCTAssertEqual(StubBackend.requests.all, Array(repeating: "GET " + Self.probe("c-quiet"), count: 2),
                           "\(failure.code): only the reads, no stop posted")
        }
    }

    func testAJobInThePocketIsLeftOutOfThePhonesStatus() async throws {
        let p = try await pair()
        let job: (String, String) -> [String: Any] = { id, conversation in
            ["type": "job_update", "job_id": id, "conversation_id": conversation, "goal": "Tidy", "phase": "running"]
        }
        p.backend.answers["/api/v1/phone/status"] = .success(["presence": "online", "mascot": "working", "waiting_approvals": 0,
                                                              "jobs": [job("job-p", ConversationLinks.pocket), job("job-t", "task-ab12"),
                                                                       ["type": "job_update", "job_id": "job-x", "goal": "Tidy",
                                                                        "phase": "running"]]])          // no conversation: left out
        let reporter = StatusReporter(backend: p.backend, mailbox: p.mac, deviceName: "Test Mac")
        let snapshot = try await reporter.snapshot(now: t0)
        XCTAssertEqual((snapshot["jobs"] as? [[String: Any]])?.map { $0["id"] as? String }, ["job-t"])
    }

    // ------------------------------------------------------------------ the backend's answers

    func testTheBackendsAnswersBecomeTheCodesThePhoneKnows() {
        func code(_ status: Int, _ body: String = "", notFound: String = "file_unavailable") -> String? {
            do { try LocalBackend.check(status: status, data: Data(body.utf8), notFound: notFound); return nil } catch {
                return (error as? BridgeError)?.code
            }
        }
        func says(_ detail: String) -> String { #"{"detail": "\#(detail)"}"# }
        XCTAssertNil(code(200, "<html>"))
        XCTAssertEqual(code(400, says("bad_request")), "bad_request")
        XCTAssertEqual(code(409, says("conversation_exists")), "conversation_exists")
        XCTAssertEqual(code(409, says("mac_busy")), "mac_busy")
        XCTAssertEqual(code(409), "mac_busy")
        XCTAssertEqual(code(409, "<html>"), "mac_busy")
        XCTAssertEqual(code(409, #"{"detail": [{"loc": ["query", "kind"]}]}"#), "mac_busy", "a validation error names no code")
        XCTAssertEqual(code(404, says("not_found")), "not_found")
        XCTAssertEqual(code(404, says("file_unavailable")), "file_unavailable", "the file reads, as before")
        XCTAssertEqual(code(404), "file_unavailable")
        XCTAssertEqual(code(404, notFound: "not_found"), "not_found")
        XCTAssertEqual(code(413), "too_large")
        XCTAssertEqual(code(422), "malformed")
        XCTAssertEqual(code(500, says("conversation_exists")), "mac_busy")
    }

    /// LocalBackend's own request path, answered in-process: the code rides in the refusal's body.
    func testLocalBackendReadsTheCodeInTheBackendsRefusal() async throws {
        URLProtocol.registerClass(StubBackend.self)
        defer { URLProtocol.unregisterClass(StubBackend.self) }
        let backend = LocalBackend(port: StubBackend.port, token: "t")
        for (status, body, expected) in [(409, #"{"detail": "conversation_exists"}"#, "conversation_exists"),
                                         (404, #"{"detail": "not_found"}"#, "not_found"),
                                         (409, #"{"detail": "busy"}"#, "mac_busy")] {
            StubBackend.answer = (status, body)
            do {
                _ = try await backend.post(Self.quickPath, body: [:])
                XCTFail("\(status) \(body) was taken as an answer")
            } catch {
                XCTAssertEqual((error as? BridgeError)?.code, expected, body)
            }
        }
        StubBackend.answer = (200, #"{"conversation_id": "x"}"#)
        let stored = try await backend.post(Self.quickPath, body: [:])
        XCTAssertEqual(stored["conversation_id"] as? String, "x")
    }
}

/// Answers requests to one port in-process, as `answer` says (tests only).
final class StubBackend: URLProtocol {
    static let port = 9                                 // the discard port: nothing real listens there
    /// `answer` and `failure` are set on the test's thread and read on CFNetwork's loader thread, so both go through
    /// `lock` (a ThreadSanitizer data race on `answer`, 2026-12-03: CFNetwork's handoff isn't one TSan can see).
    private static let lock = NSLock()
    private static var _answer: (status: Int, body: String) = (200, "{}")
    private static var _failure: URLError?
    static var answer: (status: Int, body: String) {
        get { lock.lock(); defer { lock.unlock() }; return _answer }
        set { lock.lock(); _answer = newValue; lock.unlock() }
    }
    /// When set, every request fails with it instead (no answer: a timeout, a lost connection).
    static var failure: URLError? {
        get { lock.lock(); defer { lock.unlock() }; return _failure }
        set { lock.lock(); _failure = newValue; lock.unlock() }
    }
    /// Each request as "METHOD path?query", in order.
    static let requests = Requests()

    final class Requests {
        private let lock = NSLock()
        private var seen: [String] = []
        func add(_ request: String) { lock.lock(); seen.append(request); lock.unlock() }
        func reset() { lock.lock(); seen = []; lock.unlock() }
        var all: [String] { lock.lock(); defer { lock.unlock() }; return seen }
    }

    override class func canInit(with request: URLRequest) -> Bool { request.url?.port == port }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        if let url = request.url {
            Self.requests.add("\(request.httpMethod ?? "GET") \(url.path)" + (url.query.map { "?\($0)" } ?? ""))
        }
        if let failure = Self.failure {
            client?.urlProtocol(self, didFailWithError: failure)
            return
        }
        let answer = Self.answer                        // read once: the status and body of the same answer
        guard let url = request.url, let response = HTTPURLResponse(url: url, statusCode: answer.status, httpVersion: nil,
                                                                    headerFields: ["Content-Type": "application/json"]) else { return }
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
