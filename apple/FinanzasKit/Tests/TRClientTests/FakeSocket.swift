import FinanceCore
import Foundation

@testable import TRClient

/// An in-memory websocket. Server messages are pushed with `push`; `drop`
/// simulates a lost connection.
final class FakeTransport: WebSocketTransport, @unchecked Sendable {
    typealias Script = @Sendable (String, FakeTransport) -> Void

    private let lock = NSLock()
    private let script: Script
    private var inbox: [String] = []
    private var waiter: CheckedContinuation<String, any Error>?
    private var closed = false
    private var sentLog: [String] = []
    private var headers: [String: String] = [:]

    init(script: @escaping Script) {
        self.script = script
    }

    var sent: [String] { lock.withLock { sentLog } }
    var connectHeaders: [String: String] { lock.withLock { headers } }

    func connect(url: URL, headers: [String: String]) async throws {
        lock.withLock { self.headers = headers }
    }

    func send(_ text: String) async throws {
        let isClosed = lock.withLock { () -> Bool in
            sentLog.append(text)
            return closed
        }
        if isClosed { throw TRClientError.connectionClosed }
        script(text, self)
    }

    func receive() async throws -> String {
        try await withCheckedThrowingContinuation { continuation in
            let ready: Result<String, any Error>? = lock.withLock {
                if !inbox.isEmpty { return .success(inbox.removeFirst()) }
                if closed { return .failure(TRClientError.connectionClosed) }
                waiter = continuation
                return nil
            }
            if let ready { continuation.resume(with: ready) }
        }
    }

    func push(_ message: String) {
        let target = lock.withLock { () -> CheckedContinuation<String, any Error>? in
            if let waiter {
                self.waiter = nil
                return waiter
            }
            inbox.append(message)
            return nil
        }
        target?.resume(returning: message)
    }

    func drop() {
        let target = lock.withLock { () -> CheckedContinuation<String, any Error>? in
            closed = true
            defer { waiter = nil }
            return waiter
        }
        target?.resume(throwing: URLError(.networkConnectionLost))
    }

    func close() async { drop() }
}

/// A scripted Trade Republic websocket server. `respond` gets each `sub`
/// (id, payload, transport, connection index) and pushes the answers.
final class FakeTRServer: @unchecked Sendable {
    typealias Responder = @Sendable (_ id: Int, _ payload: JSONValue, _ transport: FakeTransport, _ connection: Int) -> Void

    private let lock = NSLock()
    private let handshakeReply: String
    private let respond: Responder
    private var created: [FakeTransport] = []

    init(handshakeReply: String = "connected", respond: @escaping Responder) {
        self.handshakeReply = handshakeReply
        self.respond = respond
    }

    var transports: [FakeTransport] { lock.withLock { created } }

    /// Every message sent over every connection.
    var sent: [String] { transports.flatMap(\.sent) }

    /// The payloads of every `sub` message.
    var subscriptions: [JSONValue] {
        sent.compactMap { message in
            guard message.hasPrefix("sub ") else { return nil }
            let parts = message.split(separator: " ", maxSplits: 2)
            return parts.count == 3 ? try? JSONValue(parsing: String(parts[2])) : nil
        }
    }

    var factory: WebSocketTransportFactory {
        { [self] in
            let transport = FakeTransport { [weak self] text, transport in self?.handle(text, transport) }
            lock.withLock { created.append(transport) }
            return transport
        }
    }

    private func handle(_ text: String, _ transport: FakeTransport) {
        if text.hasPrefix("connect ") {
            transport.push(handshakeReply)
            return
        }
        guard text.hasPrefix("sub ") else { return }
        let parts = text.split(separator: " ", maxSplits: 2)
        guard parts.count == 3, let id = Int(parts[1]), let payload = try? JSONValue(parsing: String(parts[2])) else {
            return
        }
        let connection = lock.withLock { created.firstIndex { $0 === transport } ?? 0 }
        respond(id, payload, transport, connection)
    }
}

/// A clock tests can move forward.
final class TestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var current: Date

    init(_ start: Date = Date(timeIntervalSince1970: 1_750_000_000)) {
        current = start
    }

    var now: Date { lock.withLock { current } }
    func advance(_ seconds: TimeInterval) { lock.withLock { current += seconds } }
    var closure: @Sendable () -> Date { { [self] in now } }
}
