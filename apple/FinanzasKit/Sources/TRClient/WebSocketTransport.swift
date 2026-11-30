import Foundation

/// A text websocket connection. `URLSessionWebSocketTransport` is the real one;
/// tests script a fake.
public protocol WebSocketTransport: Sendable {
    func connect(url: URL, headers: [String: String]) async throws
    func send(_ text: String) async throws
    /// The next text message. Throws once the connection is closed or lost.
    func receive() async throws -> String
    func close() async
}

/// `URLSessionWebSocketTask` transport.
public final class URLSessionWebSocketTransport: WebSocketTransport, @unchecked Sendable {
    private let session: URLSession
    private let lock = NSLock()
    private var task: URLSessionWebSocketTask?

    public init(session: URLSession = URLSession(configuration: .ephemeral)) {
        self.session = session
    }

    private var currentTask: URLSessionWebSocketTask {
        get throws {
            guard let current = lock.withLock({ self.task }) else { throw TRClientError.connectionClosed }
            return current
        }
    }

    public func connect(url: URL, headers: [String: String]) async throws {
        var request = URLRequest(url: url)
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        request.httpShouldHandleCookies = false
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = 32 * 1024 * 1024
        lock.withLock { self.task = task }
        task.resume()
    }

    public func send(_ text: String) async throws {
        try await currentTask.send(.string(text))
    }

    public func receive() async throws -> String {
        switch try await currentTask.receive() {
        case .string(let text): return text
        case .data(let data): return String(decoding: data, as: UTF8.self)
        @unknown default: throw TRClientError.invalidResponse
        }
    }

    public func close() async {
        let task = lock.withLock { () -> URLSessionWebSocketTask? in
            defer { self.task = nil }
            return self.task
        }
        task?.cancel(with: .normalClosure, reason: nil)
    }
}
