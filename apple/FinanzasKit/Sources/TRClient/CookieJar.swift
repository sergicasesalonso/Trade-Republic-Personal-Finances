import Foundation

/// A cookie as the client stores it (Codable so it can live in the Keychain).
public struct StoredCookie: Codable, Sendable, Hashable {
    public var name: String
    public var value: String
    /// Host or `.domain` the cookie belongs to.
    public var domain: String
    public var path: String
    /// `nil` for session cookies (they are kept anyway, like pytr's `ignore_discard`).
    public var expiresAt: Date?
    public var secure: Bool

    public init(name: String, value: String, domain: String, path: String = "/", expiresAt: Date? = nil, secure: Bool = false) {
        self.name = name
        self.value = value
        self.domain = domain
        self.path = path
        self.expiresAt = expiresAt
        self.secure = secure
    }

    /// RFC 6265 domain matching.
    func matches(_ url: URL, now: Date) -> Bool {
        guard let host = url.host?.lowercased() else { return false }
        if let expiresAt, expiresAt <= now { return false }
        if secure, !["https", "wss"].contains(url.scheme?.lowercased() ?? "") { return false }
        let bare = domain.lowercased().hasPrefix(".") ? String(domain.lowercased().dropFirst()) : domain.lowercased()
        guard host == bare || host.hasSuffix("." + bare) else { return false }
        let requestPath = url.path.isEmpty ? "/" : url.path
        return path.isEmpty || path == "/" || requestPath == path || requestPath.hasPrefix(path.hasSuffix("/") ? path : path + "/")
    }
}

/// Minimal cookie jar. URLSession's own cookie handling is disabled so the same
/// code path works with the real network, `URLProtocol` mocks and the websocket.
struct CookieJar: Sendable {
    private(set) var cookies: [StoredCookie] = []

    init(_ cookies: [StoredCookie] = []) {
        self.cookies = cookies
    }

    var isEmpty: Bool { cookies.isEmpty }

    /// Stores the `Set-Cookie` headers of `response`. Returns whether anything changed.
    @discardableResult
    mutating func store(from response: HTTPURLResponse, now: Date) -> Bool {
        guard let url = response.url, let header = response.value(forHTTPHeaderField: "Set-Cookie") else { return false }
        let parsed = HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": header], for: url)
        for cookie in parsed {
            let stored = StoredCookie(
                name: cookie.name, value: cookie.value, domain: cookie.domain, path: cookie.path.isEmpty ? "/" : cookie.path,
                expiresAt: cookie.expiresDate, secure: cookie.isSecure)
            cookies.removeAll { $0.name == stored.name && $0.domain == stored.domain && $0.path == stored.path }
            if let expiresAt = stored.expiresAt, expiresAt <= now { continue }
            cookies.append(stored)
        }
        return !parsed.isEmpty
    }

    /// The `Cookie` header for `url`, or `nil` when no cookie applies.
    func header(for url: URL, now: Date) -> String? {
        let values = cookies.filter { $0.matches(url, now: now) }.map { "\($0.name)=\($0.value)" }
        return values.isEmpty ? nil : values.joined(separator: "; ")
    }

    mutating func removeAll() { cookies.removeAll() }

    func encoded() throws -> Data { try JSONEncoder().encode(cookies) }

    static func decode(_ data: Data) -> CookieJar {
        CookieJar((try? JSONDecoder().decode([StoredCookie].self, from: data)) ?? [])
    }
}
