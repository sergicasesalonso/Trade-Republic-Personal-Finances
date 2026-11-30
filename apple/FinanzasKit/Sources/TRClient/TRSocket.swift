import FinanceCore
import Foundation

/// Creates a fresh transport for each (re)connection.
public typealias WebSocketTransportFactory = @Sendable () -> any WebSocketTransport

/// A live subscription: its id and the stream of (delta-resolved) payloads.
public struct TRSubscription: Sendable {
    public let id: Int
    public let values: AsyncThrowingStream<JSONValue, any Error>
}

/// The Trade Republic websocket protocol (pytr 0.4.10).
///
/// - Handshake: `connect 31 {…}` answered by `connected`, with the session cookies.
/// - `sub <id> <json>` subscribes; answers are `<id> <code> <payload>` where
///   `A` is a full payload, `D` a delta against the previous one, `C` closes
///   the subscription and `E` is an error.
/// - `unsub <id>` ends a subscription (also when the stream's consumer stops).
///
/// If the connection drops with live subscriptions, it reconnects and subscribes
/// them again; if that fails their streams end with `TRClientError.connectionClosed`.
public actor TRSocket {
    private struct Subscription {
        var payload: JSONValue
        var continuation: AsyncThrowingStream<JSONValue, any Error>.Continuation
        var previous: String?
    }

    private let configuration: TRConfiguration
    private let makeTransport: WebSocketTransportFactory
    private let headers: @Sendable () async -> [String: String]
    private var transport: (any WebSocketTransport)?
    private var connecting: Task<any WebSocketTransport, any Error>?
    private var generation = 0
    private var closeEpoch = 0
    private var nextID = 1
    private var subscriptions: [Int: Subscription] = [:]

    /// - Parameters:
    ///   - headers: handshake headers (cookies), read on every connection.
    ///   - makeTransport: a new transport per connection.
    public init(
        configuration: TRConfiguration = TRConfiguration(),
        headers: @escaping @Sendable () async -> [String: String] = { [:] },
        makeTransport: @escaping WebSocketTransportFactory = { URLSessionWebSocketTransport() }
    ) {
        self.configuration = configuration
        self.headers = headers
        self.makeTransport = makeTransport
    }

    /// The handshake message, keys in the web frontend's order.
    nonisolated var connectMessage: String {
        let locale = (try? JSONValue.string(configuration.locale).jsonString()) ?? "\"es\""
        return "connect 31 {\"locale\":\(locale),\"platformId\":\"webtrading\","
            + "\"platformVersion\":\"chrome - 94.0.4606\",\"clientId\":\"app.traderepublic.com\",\"clientVersion\":\"5582\"}"
    }

    /// Ids of the live subscriptions.
    public var activeSubscriptionIDs: [Int] { subscriptions.keys.sorted() }

    // MARK: - Subscriptions

    /// Subscribes to `payload` and returns its updates. Stopping the iteration unsubscribes.
    public func subscribe(_ payload: JSONValue) async throws -> AsyncThrowingStream<JSONValue, any Error> {
        try await open(payload).values
    }

    /// Like `subscribe`, but also returns the subscription id.
    public func open(_ payload: JSONValue) async throws -> TRSubscription {
        let id = nextID
        nextID += 1
        let (stream, continuation) = AsyncThrowingStream<JSONValue, any Error>.makeStream()
        continuation.onTermination = { [weak self] _ in
            guard let self else { return }
            Task { await self.unsubscribe(id) }
        }
        subscriptions[id] = Subscription(payload: payload, continuation: continuation, previous: nil)
        do {
            let transport = try await transportReady()
            try await transport.send("sub \(id) \(try payload.jsonString())")
        } catch {
            subscriptions[id] = nil
            continuation.finish(throwing: error)
            throw error
        }
        return TRSubscription(id: id, values: stream)
    }

    /// The first answer to `payload`, then unsubscribes (pytr's `run_blocking`).
    public func request(_ payload: JSONValue, timeout: Duration? = nil) async throws -> JSONValue {
        let subscription = try await open(payload)
        do {
            let value = try await TimeoutRace.run(timeout ?? configuration.requestTimeout) {
                for try await value in subscription.values { return value }
                throw TRClientError.subscriptionClosed
            }
            await unsubscribe(subscription.id)
            return value
        } catch {
            await unsubscribe(subscription.id)
            throw error
        }
    }

    /// Ends a subscription (no-op when it already ended).
    public func unsubscribe(_ id: Int) async {
        guard let subscription = subscriptions.removeValue(forKey: id) else { return }
        subscription.continuation.finish()
        try? await transport?.send("unsub \(id)")
    }

    /// Ends every subscription and closes the connection.
    public func close() async {
        generation += 1
        closeEpoch += 1
        let ended = subscriptions
        subscriptions = [:]
        for subscription in ended.values { subscription.continuation.finish() }
        connecting?.cancel()
        connecting = nil
        let current = transport
        transport = nil
        await current?.close()
    }

    // MARK: - Connection

    private func transportReady() async throws -> any WebSocketTransport {
        if let transport { return transport }
        if let connecting { return try await connecting.value }
        let task = Task { try await self.openConnection() }
        connecting = task
        defer { connecting = nil }
        return try await task.value
    }

    private func openConnection() async throws -> any WebSocketTransport {
        let candidate = makeTransport()
        do {
            try await candidate.connect(url: configuration.webSocketURL, headers: await headers())
            try await candidate.send(connectMessage)
            let answer = try await TimeoutRace.run(configuration.requestTimeout) { try await candidate.receive() }
            guard answer == "connected" else { throw TRClientError.handshakeFailed(answer) }
        } catch {
            await candidate.close()
            throw error
        }
        generation += 1
        transport = candidate
        startReceiving(candidate, generation: generation)
        return candidate
    }

    private func startReceiving(_ transport: any WebSocketTransport, generation: Int) {
        Task { [weak self] in
            while true {
                do {
                    let message = try await transport.receive()
                    guard let self else { return }
                    await self.handle(message)
                } catch {
                    await self?.connectionLost(generation: generation)
                    return
                }
            }
        }
    }

    private func connectionLost(generation lost: Int) async {
        guard lost == generation else { return }
        transport = nil
        let pending = Set(subscriptions.keys)
        guard !pending.isEmpty else { return }
        let epoch = closeEpoch
        var delay = configuration.reconnectDelay
        for _ in 0..<max(configuration.maxReconnectAttempts, 0) {
            try? await Task.sleep(for: delay)
            guard epoch == closeEpoch else { return }
            do {
                let transport = try await transportReady()
                for id in pending.sorted() {
                    guard var subscription = subscriptions[id] else { continue }
                    subscription.previous = nil
                    subscriptions[id] = subscription
                    try await transport.send("sub \(id) \(try subscription.payload.jsonString())")
                }
                return
            } catch {
                delay *= 2
            }
        }
        for id in pending {
            subscriptions.removeValue(forKey: id)?.continuation.finish(throwing: TRClientError.connectionClosed)
        }
    }

    // MARK: - Messages

    /// Routes `<id> <code> <payload>` to its subscription.
    private func handle(_ message: String) async {
        guard let space = message.firstIndex(of: " "), let id = Int(message[..<space]),
            var subscription = subscriptions[id]
        else { return }
        let rest = message[message.index(after: space)...]
        guard let code = rest.first else { return }
        let body = String(rest.dropFirst().drop(while: \.isWhitespace))

        switch code {
        case "A":
            subscription.previous = body
            subscriptions[id] = subscription
            deliver(body, to: id)
        case "D":
            guard let previous = subscription.previous,
                let full = try? DeltaDecoder.apply(previous: previous, delta: body)
            else {
                fail(id, with: TRClientError.invalidResponse)
                return
            }
            subscription.previous = full
            subscriptions[id] = subscription
            deliver(full, to: id)
        case "C":
            subscriptions[id] = nil
            subscription.continuation.finish()
        case "E":
            let payload = body.isEmpty ? JSONValue.object([:]) : ((try? JSONValue(parsing: body)) ?? .string(body))
            let error = TRClientError.subscriptionFailed(payload: payload)
            // Like pytr: unsubscribe first, then report the error.
            try? await transport?.send("unsub \(id)")
            fail(id, with: error.requiresLogin ? TRClientError.unauthorized : error)
        default:
            return
        }
    }

    private func deliver(_ body: String, to id: Int) {
        guard let subscription = subscriptions[id] else { return }
        if body.isEmpty {
            subscription.continuation.yield(.object([:]))
        } else if let value = try? JSONValue(parsing: body) {
            subscription.continuation.yield(value)
        } else {
            fail(id, with: TRClientError.invalidResponse)
        }
    }

    private func fail(_ id: Int, with error: any Error) {
        subscriptions.removeValue(forKey: id)?.continuation.finish(throwing: error)
    }
}

/// Races an operation against a timeout without waiting for the loser, so a
/// receive that ignores cancellation cannot block the caller.
enum TimeoutRace {
    static func run<T: Sendable>(_ timeout: Duration, _ operation: @escaping @Sendable () async throws -> T)
        async throws -> T
    {
        let gate = Gate<T>()
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                gate.install(continuation)
                let work = Task {
                    do { gate.resume(.success(try await operation())) } catch { gate.resume(.failure(error)) }
                }
                let timer = Task {
                    try? await Task.sleep(for: timeout)
                    gate.resume(.failure(TRClientError.timeout))
                }
                gate.onFinish {
                    work.cancel()
                    timer.cancel()
                }
            }
        } onCancel: {
            gate.resume(.failure(CancellationError()))
        }
    }

    /// Resumes a continuation exactly once, whoever comes first.
    final class Gate<T: Sendable>: @unchecked Sendable {
        private let lock = NSLock()
        private var continuation: CheckedContinuation<T, any Error>?
        private var pending: Result<T, any Error>?
        private var finished = false
        private var cleanups: [@Sendable () -> Void] = []

        func install(_ continuation: CheckedContinuation<T, any Error>) {
            let early: Result<T, any Error>? = lock.withLock {
                if let pending { return pending }
                self.continuation = continuation
                return nil
            }
            if let early { continuation.resume(with: early) }
        }

        func resume(_ result: Result<T, any Error>) {
            let (target, actions): (CheckedContinuation<T, any Error>?, [@Sendable () -> Void]) = lock.withLock {
                guard !finished else { return (nil, []) }
                finished = true
                let target = continuation
                continuation = nil
                if target == nil { pending = result }
                defer { cleanups = [] }
                return (target, cleanups)
            }
            target?.resume(with: result)
            actions.forEach { $0() }
        }

        func onFinish(_ action: @escaping @Sendable () -> Void) {
            let runNow = lock.withLock { () -> Bool in
                if finished { return true }
                cleanups.append(action)
                return false
            }
            if runNow { action() }
        }
    }
}
