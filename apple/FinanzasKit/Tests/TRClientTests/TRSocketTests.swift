import FinanceCore
import Foundation
import Testing

@testable import TRClient

@Suite("TRSocket")
struct TRSocketTests {
    func makeSocket(_ server: FakeTRServer, cookie: String = "tr_session=abc") -> TRSocket {
        var configuration = TRConfiguration(requestTimeout: .milliseconds(500), reconnectDelay: .milliseconds(5))
        configuration.locale = "es"
        return TRSocket(
            configuration: configuration, headers: { ["Cookie": cookie] }, makeTransport: server.factory)
    }

    @Test("handshake, sub and unsub messages")
    func handshake() async throws {
        let server = FakeTRServer { id, payload, transport, _ in
            if payload["type"] == "x" { transport.push("\(id) A {\"ok\":true}") }
        }
        let socket = makeSocket(server)
        let value = try await socket.request(["type": "x"])
        #expect(value == ["ok": true])
        let sent = server.transports[0].sent
        #expect(
            sent.first
                == "connect 31 {\"locale\":\"es\",\"platformId\":\"webtrading\",\"platformVersion\":\"chrome - 94.0.4606\",\"clientId\":\"app.traderepublic.com\",\"clientVersion\":\"5582\"}"
        )
        #expect(sent.dropFirst().first == "sub 1 {\"type\":\"x\"}")
        #expect(sent.last == "unsub 1")
        #expect(server.transports[0].connectHeaders["Cookie"] == "tr_session=abc")
        #expect(await socket.activeSubscriptionIDs.isEmpty)
        await socket.close()
    }

    @Test("A then D deltas, C ends the stream; unknown ids are ignored")
    func deltas() async throws {
        let server = FakeTRServer { id, _, transport, _ in
            transport.push("99 A {\"other\":1}")
            transport.push("\(id) A {\"a\":1,\"b\":2}")
            transport.push("\(id) D =6\t+3\t=7")
            transport.push("\(id) D =1\t-12\t+%22z%22%3A0%7D")
            transport.push("\(id) C")
        }
        let socket = makeSocket(server)
        var values: [JSONValue] = []
        for try await value in try await socket.subscribe(["type": "y"]) { values.append(value) }
        #expect(values == [["a": 1, "b": 2], ["a": 13, "b": 2], ["z": 0]])
        #expect(!server.sent.contains("unsub 1"))
        await socket.close()
    }

    @Test("E fails the stream with a typed error and unsubscribes")
    func errorMessage() async throws {
        let server = FakeTRServer { id, payload, transport, _ in
            let code = payload["type"] == "auth" ? "AUTHENTICATION_ERROR" : "BAD_SUBSCRIPTION_TYPE"
            transport.push("\(id) E {\"errors\":[{\"errorCode\":\"\(code)\"}]}")
        }
        let socket = makeSocket(server)
        await #expect(throws: TRClientError.subscriptionFailed(payload: ["errors": [["errorCode": "BAD_SUBSCRIPTION_TYPE"]]])) {
            try await socket.request(["type": "bad"])
        }
        await #expect(throws: TRClientError.unauthorized) {
            try await socket.request(["type": "auth"])
        }
        #expect(server.sent.contains("unsub 1"))
        #expect(server.sent.contains("unsub 2"))
        await socket.close()
    }

    @Test("a wrong handshake answer is an error")
    func badHandshake() async throws {
        let server = FakeTRServer(handshakeReply: "nope") { _, _, _, _ in }
        let socket = makeSocket(server)
        await #expect(throws: TRClientError.handshakeFailed("nope")) {
            try await socket.request(["type": "x"])
        }
    }

    @Test("requests time out and unsubscribe")
    func timeout() async throws {
        let server = FakeTRServer { _, _, _, _ in }
        let socket = makeSocket(server)
        await #expect(throws: TRClientError.timeout) {
            try await socket.request(["type": "slow"], timeout: .milliseconds(50))
        }
        #expect(server.sent.last == "unsub 1")
        await socket.close()
    }

    @Test("stopping the iteration unsubscribes")
    func cancelIteration() async throws {
        let server = FakeTRServer { id, _, transport, _ in
            transport.push("\(id) A {\"n\":1}")
            transport.push("\(id) A {\"n\":2}")
        }
        let socket = makeSocket(server)
        for try await value in try await socket.subscribe(["type": "ticker"]) {
            #expect(value == ["n": 1])
            break
        }
        for _ in 0..<100 where !server.sent.contains("unsub 1") {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(server.sent.contains("unsub 1"))
        await socket.close()
    }

    @Test("reconnects and subscribes again after a dropped connection")
    func reconnect() async throws {
        let server = FakeTRServer { id, _, transport, connection in
            transport.push("\(id) A {\"v\":\(connection + 1)}")
            if connection == 0 { transport.drop() }
        }
        let socket = makeSocket(server)
        var values: [JSONValue] = []
        for try await value in try await socket.subscribe(["type": "portfolio"]) {
            values.append(value)
            if values.count == 2 { break }
        }
        #expect(values == [["v": 1], ["v": 2]])
        #expect(server.transports.count == 2)
        #expect(server.transports[1].sent.contains("sub 1 {\"type\":\"portfolio\"}"))
        await socket.close()
    }

    @Test("gives up after the reconnection attempts")
    func reconnectFails() async throws {
        let server = FakeTRServer { id, _, transport, _ in
            transport.push("\(id) A {\"v\":1}")
            transport.drop()
        }
        var configuration = TRConfiguration(requestTimeout: .milliseconds(200), maxReconnectAttempts: 2, reconnectDelay: .milliseconds(5))
        configuration.locale = "es"
        let failing = FailingAfterFirst(server.factory)
        let socket = TRSocket(configuration: configuration, makeTransport: failing.factory)
        var values: [JSONValue] = []
        await #expect(throws: TRClientError.connectionClosed) {
            for try await value in try await socket.subscribe(["type": "portfolio"]) { values.append(value) }
        }
        #expect(values == [["v": 1]])
        await socket.close()
    }
}

/// Hands out a working transport first and refusing ones afterwards.
final class FailingAfterFirst: @unchecked Sendable {
    private let lock = NSLock()
    private let base: WebSocketTransportFactory
    private var count = 0

    init(_ base: @escaping WebSocketTransportFactory) {
        self.base = base
    }

    var factory: WebSocketTransportFactory {
        { [self] in
            let first = lock.withLock { () -> Bool in
                count += 1
                return count == 1
            }
            return first ? base() : RefusingTransport()
        }
    }
}

struct RefusingTransport: WebSocketTransport {
    func connect(url: URL, headers: [String: String]) async throws { throw URLError(.cannotConnectToHost) }
    func send(_ text: String) async throws { throw URLError(.notConnectedToInternet) }
    func receive() async throws -> String { throw URLError(.notConnectedToInternet) }
    func close() async {}
}
