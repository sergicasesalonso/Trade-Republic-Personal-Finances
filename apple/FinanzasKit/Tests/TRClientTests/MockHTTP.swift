import FinanceCore
import Foundation

@testable import TRClient

/// A scripted HTTP server for one test, reached through `MockURLProtocol`.
/// Each server has its own host so tests can run in parallel.
final class MockServer: @unchecked Sendable {
    struct Reply {
        var status: Int
        var json: JSONValue?
        var headers: [String: String]
    }

    struct Recorded {
        var method: String
        var path: String
        var headers: [String: String]
        var body: JSONValue?
    }

    let host = "tr-\(UUID().uuidString.lowercased()).test"
    private let lock = NSLock()
    private var routes: [String: [Reply]] = [:]
    private var log: [Recorded] = []

    init() {
        MockURLProtocol.register(self)
    }

    var configuration: TRConfiguration {
        TRConfiguration(
            apiBaseURL: URL(string: "https://\(host)")!, webSocketURL: URL(string: "wss://\(host)")!,
            timeZone: TimeZone(identifier: "Europe/Madrid")!, loginPollInterval: .milliseconds(5),
            requestTimeout: .milliseconds(500), reconnectDelay: .milliseconds(5))
    }

    var urlSession: URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [MockURLProtocol.self]
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        return URLSession(configuration: configuration)
    }

    /// Queues replies for `"METHOD /path"`; the last one repeats.
    func on(_ route: String, status: Int = 200, json: JSONValue? = nil, headers: [String: String] = [:]) {
        lock.withLock { routes[route, default: []].append(Reply(status: status, json: json, headers: headers)) }
    }

    var requests: [Recorded] { lock.withLock { log } }

    func requests(to route: String) -> [Recorded] {
        requests.filter { "\($0.method) \($0.path)" == route }
    }

    func reply(to request: URLRequest) -> (HTTPURLResponse, Data) {
        let url = request.url!
        let method = request.httpMethod ?? "GET"
        let body = MockURLProtocol.body(of: request).flatMap { try? JSONValue(data: $0) }
        let reply: Reply? = lock.withLock {
            log.append(Recorded(method: method, path: url.path, headers: request.allHTTPHeaderFields ?? [:], body: body))
            let key = "\(method) \(url.path)"
            guard var queue = routes[key], !queue.isEmpty else { return nil }
            let next = queue.count > 1 ? queue.removeFirst() : queue[0]
            routes[key] = queue
            return next
        }
        let chosen = reply ?? Reply(status: 404, json: ["errors": [["errorCode": "NOT_ROUTED"]]], headers: [:])
        var headers = chosen.headers
        headers["Content-Type"] = "application/json"
        let data = (try? chosen.json?.jsonString()).map { Data($0.utf8) } ?? Data()
        return (HTTPURLResponse(url: url, statusCode: chosen.status, httpVersion: "HTTP/1.1", headerFields: headers)!, data)
    }
}

/// Routes requests to the `MockServer` registered for their host.
final class MockURLProtocol: URLProtocol {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var servers: [String: MockServer] = [:]

    static func register(_ server: MockServer) { lock.withLock { servers[server.host] = server } }
    static func unregister(_ host: String) { lock.withLock { _ = servers.removeValue(forKey: host) } }
    private static func server(for host: String) -> MockServer? { lock.withLock { servers[host] } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let host = request.url?.host, let server = MockURLProtocol.server(for: host) else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotFindHost))
            return
        }
        let (response, data) = server.reply(to: request)
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    /// URLSession hands bodies to protocols as a stream.
    static func body(of request: URLRequest) -> Data? {
        if let body = request.httpBody { return body }
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            guard count > 0 else { break }
            data.append(buffer, count: count)
        }
        return data
    }
}
