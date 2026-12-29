import Foundation
import Network
import XCTest
@testable import BridgeCore

final class WebSocketControlTests: XCTestCase {
    /// A port that takes a connection and never answers, so an opened socket stays. Where nothing listens the refusal
    /// comes within milliseconds and clears the socket, on a slow machine before the test has looked at it.
    private func silentPort() -> Int {
        let listener = socket(AF_INET, SOCK_STREAM, 0)
        addTeardownBlock { close(listener) }
        var address = sockaddr_in()
        address.sin_family = sa_family_t(AF_INET)
        address.sin_addr.s_addr = inet_addr("127.0.0.1")
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let listens = withUnsafeMutablePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(listener, $0, size) == 0 && Darwin.listen(listener, 8) == 0
                    && getsockname(listener, $0, &size) == 0
            }
        }
        XCTAssertTrue(listens, "no port to listen on")
        return Int(UInt16(bigEndian: address.sin_port))
    }

    func testASocketIsThereTheMomentItIsOpened() {
        let port = silentPort()
        let socket = WebSocketControl(port: port, token: "t", path: "/ws/arslan/pocket")
        defer { socket.stop() }
        XCTAssertNil(socket.currentTask)
        socket.start()
        XCTAssertNotNil(socket.currentTask, "a frame sent right after opening must not find no socket")
        XCTAssertEqual(socket.currentTask?.originalRequest?.url?.path, "/ws/arslan/pocket")
        XCTAssertEqual(socket.currentTask?.originalRequest?.value(forHTTPHeaderField: "Origin"), "http://127.0.0.1:\(port)")
    }

    func testTheChannelsStartTheirSocketsOnOpen() {
        let channels = WebSocketChannels(port: silentPort(), token: "t")
        let socket = channels.open(conversationID: "c 1") { _ in } as? WebSocketControl
        defer { socket?.stop() }
        XCTAssertNotNil(socket?.currentTask)
        XCTAssertTrue(channels.open(conversationID: "c 1") { _ in } === socket, "one socket per conversation")
    }

    /// The first frame of a conversation's socket is its whole history, in one message. URLSession's own limit is 1 MiB:
    /// past it the socket failed at once, again after every reconnect, and the phone heard nothing of a long conversation.
    func testALongConversationsHistoryArrives() async throws {
        let socketOptions = NWParameters.tcp
        socketOptions.defaultProtocolStack.applicationProtocols.insert(NWProtocolWebSocket.Options(), at: 0)
        let listener = try NWListener(using: socketOptions, on: .any)
        let ready = expectation(description: "listening"), arrived = expectation(description: "the history")
        listener.stateUpdateHandler = { if case .ready = $0 { ready.fulfill() } }
        let words = String(repeating: "x", count: 3 << 20)
        listener.newConnectionHandler = { connection in
            connection.start(queue: .global())
            let text = NWConnection.ContentContext(identifier: "history", metadata: [NWProtocolWebSocket.Metadata(opcode: .text)])
            connection.send(content: Data(#"{"type":"history","messages":[{"message_id":1,"content":"\#(words)"}]}"#.utf8),
                            contentContext: text, completion: .idempotent)
        }
        listener.start(queue: .global())
        defer { listener.cancel() }
        await fulfillment(of: [ready], timeout: 30)
        let socket = WebSocketControl(port: Int(listener.port!.rawValue), token: "t", path: "/ws/arslan/long")
        defer { socket.stop() }
        socket.onFrame = { frame in
            let messages = frame["messages"] as? [[String: Any]]
            if (messages?.first?["content"] as? String)?.count == 3 << 20 { arrived.fulfill() }
        }
        socket.start()
        await fulfillment(of: [arrived], timeout: 30)
    }

    /// `send` runs on the poll loop and the conversation links while `stop` and `run` touch the socket from
    /// other tasks: under TSan an unlocked `task` or `stopped` fails this.
    func testSendingAndStoppingFromOtherTasksDoNotRace() async {
        let socket = WebSocketControl(port: 9, token: "t", path: "/ws/arslan/race")    // nothing listens on 9
        socket.start()
        await withTaskGroup(of: Void.self) { group in
            for _ in 0..<8 { group.addTask { try? await socket.send(["type": "ping"]) } }
            group.addTask { socket.stop() }
        }
        do {
            try await socket.send(["type": "ping"])
            XCTFail("a stopped socket took a frame")
        } catch {
            XCTAssertEqual(error as? BridgeError, .code("mac_busy"))
        }
    }
}
