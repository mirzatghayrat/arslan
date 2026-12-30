import CryptoKit
import Foundation
import XCTest
@testable import BridgeCore

final class FakeChannel: ControlChannel {
    var sent: [[String: Any]] = []
    var failures = 0                                   // the next N sends fail (socket not up yet)
    var failure: Error = BridgeError.code("mac_busy")
    let onFrame: ([String: Any]) async -> Void
    init(onFrame: @escaping ([String: Any]) async -> Void) { self.onFrame = onFrame }
    func send(_ frame: [String: Any]) async throws {
        if failures > 0 { failures -= 1; throw failure }
        sent.append(frame)
    }
}

final class FakeChannels: ConversationChannels {
    var opened: [String: FakeChannel] = [:]
    func open(conversationID: String, onFrame: @escaping ([String: Any]) async -> Void) -> ControlChannel {
        if let c = opened[conversationID] { return c }
        let c = FakeChannel(onFrame: onFrame)
        opened[conversationID] = c
        return c
    }
}

final class FakeBackend: BackendReads {
    var answers: [String: Result<[String: Any], BridgeError>] = [:]
    var asked: [String] = []
    var posted: [(String, [String: Any])] = []
    func json(_ path: String) async throws -> [String: Any] {
        asked.append(path)
        // The read the Bridge makes before linking a conversation a phone names: an ordinary one, unless a test says.
        if answers[path] == nil, path.hasSuffix("/history?limit=1") { return ["messages": []] }
        guard let answer = answers[path] else { throw BridgeError.code("mac_busy") }
        return try answer.get()
    }
    func post(_ path: String, body: [String: Any]) async throws -> [String: Any] {
        posted.append((path, body))
        guard let answer = answers["POST " + path] else { throw BridgeError.code("mac_busy") }
        return try answer.get()
    }
}

final class ConversationLinksTests: XCTestCase {
    func setUpPair(backend: BackendReads = FakeBackend()) -> (MemoryStore, Mailbox, Mailbox, FakeChannels, ConversationLinks) {
        let store = MemoryStore()
        let mac = Mailbox(deviceID: "mac-1", signing: .init(), exchange: .init(), store: store)
        let phone = Mailbox(deviceID: "iphone-1", signing: .init(), exchange: .init(), store: store)
        mac.add(peer: Peer(deviceID: "iphone-1", signing: phone.signing.publicKey, exchange: phone.exchange.publicKey))
        phone.add(peer: Peer(deviceID: "mac-1", signing: mac.signing.publicKey, exchange: mac.exchange.publicKey))
        let channels = FakeChannels()
        return (store, mac, phone, channels, ConversationLinks(channels: channels, mailbox: mac, backend: backend))
    }

    func testThePhonesWordsGoToTheirConversationOnceMarkedFromPhone() async throws {
        let (_, mac, phone, channels, links) = setUpPair()
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "find flights", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "find flights", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-42", "text": "hi", "attachments": [], "client_msg_id": "c2"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        XCTAssertEqual(channels.opened["c-1"]?.sent.count, 1, "the same client_msg_id runs once")
        XCTAssertEqual(channels.opened["c-1"]?.sent.first?["source"] as? String, "phone")
        XCTAssertEqual(channels.opened["c-42"]?.sent.first?["content"] as? String, "hi")
    }

    func testAnswersAndCardsGoBackAndTheApprovalReachesItsConversation() async throws {
        let (_, mac, phone, channels, links) = setUpPair()
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "tidy", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let chat = try XCTUnwrap(channels.opened["c-1"])
        await chat.onFrame(["type": "propose_run_command", "call_id": "k1", "pretty": "rm old/", "reason": "delete"])
        await chat.onFrame(["type": "stream_start"])
        await chat.onFrame(["type": "stream_chunk", "content": "Done."])
        await chat.onFrame(["type": "stream_end"])
        let got = try await phone.receive()
        XCTAssertEqual(got.map(\.type), ["approval.request", "chat.event"])
        XCTAssertEqual((got[1].envelope["body"] as? [String: Any])?["text"] as? String, "Done.")
        try await phone.send(type: "approval.answer", body: ["approval_id": "k1", "decision": "approve", "auth": "faceid", "ts": "t"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        XCTAssertEqual(chat.sent.last?["type"] as? String, "confirm_run_command")
    }

    func testAnApprovalGoesToTheConversationThatHoldsTheCard() async throws {
        let (_, mac, phone, channels, links) = setUpPair()
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "a", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-42", "text": "b", "attachments": [], "client_msg_id": "c2"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let other = try XCTUnwrap(channels.opened["c-42"]), chat = try XCTUnwrap(channels.opened["c-1"])
        await other.onFrame(["type": "propose_workspace_write", "call_id": "w9", "action": "Write", "path": "a.md"])
        await chat.onFrame(["type": "propose_schedule", "call_id": "s7", "name": "Daily", "when": "9:00"])
        _ = try await phone.receive()
        try await phone.send(type: "approval.answer", body: ["approval_id": "w9", "decision": "approve", "auth": "faceid", "ts": "t"], to: "mac-1")
        try await phone.send(type: "approval.answer", body: ["approval_id": "s7", "decision": "approve", "auth": "faceid", "ts": "t"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        // Each answer reaches the conversation that holds its card, whatever the order.
        XCTAssertEqual(other.sent.compactMap { $0["type"] as? String }.filter { $0.hasPrefix("confirm_") }, ["confirm_workspace_write"])
        XCTAssertEqual(chat.sent.compactMap { $0["type"] as? String }.filter { $0.hasPrefix("confirm_") }, ["confirm_schedule"])
    }

    func testAnUnknownCardOrTypeAnswersWithAnError() async throws {
        let (_, mac, phone, _, links) = setUpPair()
        try await phone.send(type: "approval.answer", body: ["approval_id": "gone", "decision": "approve", "auth": "faceid", "ts": "t"], to: "mac-1")
        try await phone.send(type: "status.subscribe", body: [:], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let errors = try await phone.receive().filter { $0.type == "error" }
        XCTAssertEqual(errors.compactMap { ($0.envelope["body"] as? [String: Any])?["code"] as? String }.sorted(),
                       ["approval_expired", "unknown_type"])
        XCTAssertTrue(errors.allSatisfy { _ in Wire.shouldNotify(type: "error", body: [:]) })
    }

    func body(_ r: Received) -> [String: Any] { r.envelope["body"] as? [String: Any] ?? [:] }

    func testTheListAndAHistoryGoBackToThePhoneThatAsked() async throws {
        let backend = FakeBackend()
        let list: [String: Any] = ["conversations": [["id": "trip", "title": "Trip", "updated_at": "2026-10-03T09:30:15Z"]]]
        let history: [String: Any] = ["conversation_id": "c-1", "messages": [
            ["id": "3", "role": "assistant", "text": "Done.", "ts": "2026-10-03T09:30:15Z", "attachments": []]]]
        backend.answers["/api/v1/phone/conversations?limit=100"] = .success(list)
        backend.answers["/api/v1/phone/conversations/c-1/history?limit=50"] = .success(history)
        backend.answers["/api/v1/phone/conversations/a%20b%2Fc/history?limit=1"] = .success(["conversation_id": "a b/c", "messages": []])
        let (_, mac, phone, _, links) = setUpPair(backend: backend)
        try await phone.send(type: "conversations.list", body: ["limit": 500], to: "mac-1")
        try await phone.send(type: "chat.history", body: ["conversation_id": "c-1", "limit": 50], to: "mac-1")
        try await phone.send(type: "chat.history", body: ["conversation_id": "a b/c", "limit": 0], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let got = try await phone.receive()
        XCTAssertEqual(got.map(\.type), ["conversations.result", "chat.history.result", "chat.history.result"])
        XCTAssertEqual((body(got[0])["conversations"] as? [[String: Any]])?.first?["title"] as? String, "Trip")
        XCTAssertEqual((body(got[1])["messages"] as? [[String: Any]])?.first?["id"] as? String, "3")
        XCTAssertEqual(body(got[2])["conversation_id"] as? String, "a b/c", "an id is one path segment, never a path")
        XCTAssertTrue(got.allSatisfy { !Wire.shouldNotify(type: $0.type, body: body($0)) }, "history never rings")
    }

    func testAFileComesWithItsEncryptedBytesAndOnlyIfTheyMatch() async throws {
        let bytes = Data("# Day 1\n".utf8)
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        let file: [String: Any] = ["id": "run_7_ab_plan.md", "name": "plan.md", "size": bytes.count,
                                   "mime_type": "text/markdown", "sha256": digest]
        let backend = FakeBackend()
        backend.answers["/api/v1/phone/files/run_7_ab_plan.md"] = .success(["file": file, "data": bytes.base64EncodedString()])
        backend.answers["/api/v1/phone/files/run_7_cd_changed.md"] = .success(
            ["file": file.merging(["id": "run_7_cd_changed.md"]) { _, b in b }, "data": Data("other".utf8).base64EncodedString()])
        backend.answers["/api/v1/phone/files/run_9_gone.md"] = .failure(.code("file_unavailable"))
        let (_, mac, phone, _, links) = setUpPair(backend: backend)
        for id in ["run_7_ab_plan.md", "run_7_cd_changed.md", "run_9_gone.md"] {
            try await phone.send(type: "file.get", body: ["file_id": id], to: "mac-1")
        }
        for received in try await mac.receive() { await links.handle(received) }
        let got = try await phone.receive()
        let offer = try XCTUnwrap(got.first { $0.type == "file.offer" })
        XCTAssertEqual(offer.asset, bytes, "decrypted by the phone's own key, checked against the header's hash")
        XCTAssertEqual(body(offer)["sha256"] as? String, digest)
        let errors = got.filter { $0.type == "error" }.map { body($0)["code"] as? String }
        XCTAssertEqual(errors, ["file_unavailable", "file_unavailable"], "changed bytes are never sent under the old reference")
    }

    func testAFinishedTurnOffersItsFilesWithoutTheirBytes() async throws {
        let backend = FakeBackend()
        let file: [String: Any] = ["id": "run_7_ab_plan.md", "name": "plan.md", "size": 8, "mime_type": "text/markdown", "sha256": "00"]
        backend.answers["/api/v1/phone/runs/7/files"] = .success(["files": [file]])
        let (_, mac, phone, channels, links) = setUpPair(backend: backend)
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "plan", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        backend.asked = []                                                     // the read before the link opened
        let chat = try XCTUnwrap(channels.opened["c-1"])
        await chat.onFrame(["type": "stream_start"])
        await chat.onFrame(["type": "stream_chunk", "content": "Here."])
        await chat.onFrame(["type": "stream_end", "message_id": 3, "run_id": 7])
        await chat.onFrame(["type": "stream_end", "message_id": 4])          // no run, nothing to ask
        let got = try await phone.receive()
        XCTAssertEqual(got.map(\.type), ["chat.event", "file.offer", "chat.event"])
        XCTAssertNil(got[1].asset)
        XCTAssertEqual(body(got[1])["id"] as? String, "run_7_ab_plan.md")
        XCTAssertEqual(backend.asked, ["/api/v1/phone/runs/7/files"])
    }

    func testAnErrorFromThePhoneIsNeverAnsweredWithAnError() async throws {
        let (_, mac, phone, _, links) = setUpPair()
        try await phone.send(type: "error", body: ["code": "unknown_type", "message": "?"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let got = try await phone.receive()
        XCTAssertTrue(got.filter { $0.type != "ack" }.isEmpty)
    }

    func testAMessageThatDidNotGoThroughRunsOnThePhonesRetry() async throws {
        let (_, mac, phone, channels, links) = setUpPair()
        let chat = channels.open(conversationID: "c-1") { _ in } as! FakeChannel
        chat.failures = 1
        let message: [String: Any] = ["conversation_id": "c-1", "text": "在干嘛", "attachments": [], "client_msg_id": "c1"]
        try await phone.send(type: "chat.send", body: message, to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        XCTAssertTrue(chat.sent.isEmpty)
        let heard = try await phone.receive()
        XCTAssertEqual(heard.filter { $0.type == "error" }.count, 1, "the phone hears it failed")
        try await phone.send(type: "chat.send", body: message, to: "mac-1")          // the phone's retry
        try await phone.send(type: "chat.send", body: message, to: "mac-1")          // and a duplicate after it
        for received in try await mac.receive() { await links.handle(received) }
        XCTAssertEqual(chat.sent.compactMap { $0["content"] as? String }, ["在干嘛"], "once, on the retry")
    }

    func testACardCarriesItsConversationsTitle() async throws {
        let backend = FakeBackend()
        backend.answers["/api/v1/phone/conversations?limit=100"] = .success(["conversations": [["id": "c-42", "title": "Trip to Acme City", "updated_at": "t"]]])
        let (_, mac, phone, channels, links) = setUpPair(backend: backend)
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-42", "text": "plan", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        try await phone.send(type: "chat.send", body: ["conversation_id": "c-7", "text": "hi", "attachments": [], "client_msg_id": "c2"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        await channels.opened["c-42"]?.onFrame(["type": "propose_schedule", "call_id": "s1", "name": "Daily", "when": "9:00"])
        await channels.opened["c-42"]?.onFrame(["type": "propose_schedule", "call_id": "s2", "name": "Weekly", "when": "Mon"])
        await channels.opened["c-7"]?.onFrame(["type": "propose_schedule", "call_id": "s3", "name": "Daily", "when": "9:00"])   // not listed
        let cards = try await phone.receive().filter { $0.type == "approval.request" }.map { $0.envelope["body"] as? [String: Any] ?? [:] }
        XCTAssertEqual(cards.map { $0["task_title"] as? String }, ["Trip to Acme City", "Trip to Acme City", "Arslan"])
        XCTAssertEqual(backend.asked.filter { $0.contains("conversations?") }.count, 2, "once per conversation")
    }

    func testABusyAnswerSaysWhichRequestItAnswers() async throws {
        let (_, mac, phone, channels, links) = setUpPair()
        let chat = channels.open(conversationID: "c-1") { _ in } as! FakeChannel
        chat.failures = 1
        chat.failure = URLError(.networkConnectionLost)         // a socket that dropped, not a Bridge error
        let sent = try await phone.send(type: "chat.send", body: ["conversation_id": "c-1", "text": "在干嘛", "attachments": [], "client_msg_id": "c1"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let error = try await phone.receive().first { $0.type == "error" }
        XCTAssertEqual((error?.envelope["body"] as? [String: Any])?["related_id"] as? String, sent.id)
    }

    func testARunCanBeReviewedFromThePhone() async throws {
        let backend = FakeBackend()
        let run: [String: Any] = ["run_id": 87, "conversation_id": "task-ab12", "state": "done", "total": 1,   // the Mac names it
                                  "steps": [["kind": "command", "tool": "run_command", "ok": true, "ms": 4200,
                                             "terminal": ["command": "npm test", "exit": 0, "lines": ["✓ 42 passed"]]]]]
        backend.answers["/api/v1/phone/runs/87"] = .success(run)
        let (_, mac, phone, _, links) = setUpPair(backend: backend)
        try await phone.send(type: "run.get", body: ["run_id": 87], to: "mac-1")
        try await phone.send(type: "run.get", body: ["run_id": "87"], to: "mac-1")          // not a number
        for received in try await mac.receive() { await links.handle(received) }
        let got = try await phone.receive()
        XCTAssertEqual(got.map(\.type), ["run.result", "error"])
        XCTAssertEqual((body(got[0])["steps"] as? [[String: Any]])?.first?["kind"] as? String, "command")
        XCTAssertEqual(body(got[1])["code"] as? String, "malformed")
        XCTAssertFalse(Wire.shouldNotify(type: "run.result", body: body(got[0])), "a review never rings")
    }

    func testATaskFromThePhoneStartsOnceAndItsProgressComesBack() async throws {
        let backend = FakeBackend()
        backend.answers["POST /api/v1/phone/tasks"] = .success(["conversation_id": "task-ab12", "job_id": "job-1"])
        let (_, mac, phone, channels, links) = setUpPair(backend: backend)
        let task: [String: Any] = ["goal": "把发票整理成表", "criteria": ["每张一行"], "client_task_id": "t1"]
        try await phone.send(type: "task.start", body: task, to: "mac-1")
        try await phone.send(type: "task.start", body: task, to: "mac-1")                   // the phone's retry
        for received in try await mac.receive() { await links.handle(received) }
        let got = try await phone.receive().filter { $0.type == "task.started" }
        XCTAssertEqual(got.count, 2, "each request answered")
        XCTAssertTrue(got.allSatisfy { body($0)["conversation_id"] as? String == "task-ab12" && body($0)["client_task_id"] as? String == "t1" })
        XCTAssertEqual(backend.posted.count, 1, "but only one task started")
        XCTAssertEqual(backend.posted[0].1["criteria"] as? [String], ["每张一行"])
        XCTAssertNotNil(ISO8601DateFormatter().date(from: backend.posted[0].1["sent_at"] as? String ?? ""), "when the phone sent it")
        let conversation = try XCTUnwrap(channels.opened["task-ab12"], "linked, so its job events reach the phone")
        await conversation.onFrame(["type": "job_update", "job_id": "job-1", "conversation_id": "task-ab12", "goal": "把发票整理成表",
                                    "phase": "running", "step": "read_file 发票-08.pdf", "run_id": 91, "origin": "phone", "criteria": []])
        let job = try await phone.receive().first { $0.type == "job.event" }
        XCTAssertEqual(body(try XCTUnwrap(job))["run_id"] as? Int, 91)
        XCTAssertEqual(body(try XCTUnwrap(job))["origin"] as? String, "phone")
    }

    func testStoppingATaskListensToItsConversationFirst() async throws {
        let backend = FakeBackend()
        backend.answers["POST /api/v1/phone/tasks/job-9/stop"] = .success(["job_id": "job-9", "stopped": true])
        let (_, mac, phone, channels, links) = setUpPair(backend: backend)
        try await phone.send(type: "task.stop", body: ["job_id": "job-9", "conversation_id": "task-xy"], to: "mac-1")
        try await phone.send(type: "task.stop", body: ["job_id": "job-404"], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        XCTAssertNotNil(channels.opened["task-xy"])
        XCTAssertEqual(backend.posted.map(\.0), ["/api/v1/phone/tasks/job-9/stop", "/api/v1/phone/tasks/job-404/stop"])
        let errors = try await phone.receive().filter { $0.type == "error" }
        XCTAssertEqual(errors.count, 1, "the one the Mac could not stop")
    }

    func testLookingAtAConversationsHistoryBringsItsUpdatesLive() async throws {
        let backend = FakeBackend()
        backend.answers["/api/v1/phone/conversations/c-7/history?limit=50"] = .success(["conversation_id": "c-7", "messages": []])
        let (_, mac, phone, channels, links) = setUpPair(backend: backend)
        try await phone.send(type: "chat.history", body: ["conversation_id": "c-7", "limit": 50], to: "mac-1")
        for received in try await mac.receive() { await links.handle(received) }
        let opened = try XCTUnwrap(channels.opened["c-7"])
        await opened.onFrame(["type": "message", "message_id": 12, "content": "整理好了", "role": "arslan", "job_id": "job-1", "run_id": 91])
        await opened.onFrame(["type": "message", "message_id": 13, "content": "mine", "role": "user", "source": "phone"])
        let events = try await phone.receive().filter { $0.type == "chat.event" }.map(body)
        XCTAssertEqual(events.count, 1, "a task's result, not the phone's own words")
        XCTAssertEqual(events[0]["text"] as? String, "整理好了")
        XCTAssertEqual(events[0]["job_id"] as? String, "job-1")
        XCTAssertEqual(events[0]["run_id"] as? Int, 91)
        XCTAssertTrue(Wire.shouldNotify(type: "chat.event", body: events[0]), "a finished task rings")
    }
}
