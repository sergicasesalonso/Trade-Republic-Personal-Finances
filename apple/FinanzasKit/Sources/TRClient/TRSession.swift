import FinanceCore
import Foundation

/// The device description the web frontend sends as `X-TR-Device-Info` (base64 JSON).
public struct DeviceInfo: Codable, Sendable, Hashable {
    public var stableDeviceId: String
    public var browser: String
    public var browserVersion: String
    public var os: String
    public var osVersion: String
    public var timezone: String
    /// JavaScript's sign: minutes *behind* UTC (Madrid in summer is -120).
    public var timezoneOffset: Int
    public var screen: String
    public var preferredLanguages: [String]
    public var numberOfCores: Int

    public init(configuration: TRConfiguration, stableDeviceId: String, now: Date = Date()) {
        self.stableDeviceId = stableDeviceId
        browser = "Chrome"
        browserVersion = DeviceInfo.chromeVersion(in: configuration.userAgent)
        os = configuration.operatingSystem
        osVersion = configuration.operatingSystemVersion
        timezone = configuration.timeZone.identifier
        timezoneOffset = -configuration.timeZone.secondsFromGMT(for: now) / 60
        screen = configuration.screen
        preferredLanguages = [configuration.locale]
        numberOfCores = configuration.numberOfCores
    }

    /// Base64 of the JSON, as the header carries it.
    public func headerValue() throws -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(self).base64EncodedString()
    }

    static func chromeVersion(in userAgent: String) -> String {
        guard let range = userAgent.range(of: "Chrome/") else { return "" }
        return String(userAgent[range.upperBound...].prefix { $0.isNumber || $0 == "." })
    }
}

/// The authenticated web session: cookies (persisted in the `SecureStore`),
/// the 290-second session refresh and the REST calls that use it.
public actor TRSession {
    public nonisolated let configuration: TRConfiguration
    public nonisolated let secureStore: any SecureStore
    private let urlSession: URLSession
    private let now: @Sendable () -> Date
    private var jar: CookieJar
    private var sessionExpiresAt = Date.distantPast
    private var securitiesAccountNumber: String?
    /// Computed once per session, like the web frontend and pytr do.
    private var deviceInfoHeader: String?

    /// - Parameters:
    ///   - urlSession: injectable for tests (`URLProtocol` mocks). Its cookie storage is not used.
    ///   - now: clock, injectable for tests.
    public init(
        configuration: TRConfiguration = TRConfiguration(),
        secureStore: any SecureStore,
        urlSession: URLSession = TRSession.makeURLSession(),
        now: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.configuration = configuration
        self.secureStore = secureStore
        self.urlSession = urlSession
        self.now = now
        let saved: Data? = (try? secureStore.data(for: .cookies)) ?? nil
        jar = saved.map(CookieJar.decode) ?? CookieJar()
    }

    /// An ephemeral session that leaves cookies to the client.
    public static func makeURLSession() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        configuration.httpCookieAcceptPolicy = .never
        configuration.timeoutIntervalForRequest = 30
        return URLSession(configuration: configuration)
    }

    // MARK: - Cookies

    /// Whether there are session cookies (a login happened and was not cleared).
    public var hasSession: Bool { !jar.isEmpty }

    public var cookies: [StoredCookie] { jar.cookies }

    /// Headers for the websocket handshake: the session cookies and the user agent.
    public func webSocketHeaders() -> [String: String] {
        var headers = ["User-Agent": configuration.userAgent]
        if let cookie = jar.header(for: configuration.webSocketURL, now: now()) { headers["Cookie"] = cookie }
        return headers
    }

    /// Forgets the session (cookies in memory and in the store).
    public func clearSession() throws {
        jar.removeAll()
        sessionExpiresAt = .distantPast
        securitiesAccountNumber = nil
        try secureStore.setData(nil, for: .cookies)
    }

    func persistCookies() throws {
        try secureStore.setData(jar.isEmpty ? nil : try jar.encoded(), for: .cookies)
    }

    // MARK: - HTTP

    /// Sends `request` with the session cookies and stores the cookies it sets.
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        var request = request
        request.httpShouldHandleCookies = false
        request.setValue(configuration.userAgent, forHTTPHeaderField: "User-Agent")
        if let url = request.url, let cookie = jar.header(for: url, now: now()) {
            request.setValue(cookie, forHTTPHeaderField: "Cookie")
        }
        let (data, response) = try await urlSession.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw TRClientError.invalidResponse }
        if jar.store(from: http, now: now()), !jar.isEmpty {
            try? persistCookies()
        }
        return (data, http)
    }

    /// The headers Trade Republic requires on the v2 login calls.
    func loginHeaders() throws -> [String: String] {
        let deviceInfo: String
        if let deviceInfoHeader {
            deviceInfo = deviceInfoHeader
        } else {
            let device = DeviceInfo(
                configuration: configuration, stableDeviceId: try secureStore.stableDeviceID(), now: now())
            deviceInfo = try device.headerValue()
            deviceInfoHeader = deviceInfo
        }
        return [
            "X-TR-Device-Info": deviceInfo,
            "X-TR-App-Version": configuration.appVersion,
            "X-Tr-Platform": configuration.platform,
            "Accept-Language": configuration.locale,
        ]
    }

    func request(_ path: String, method: String = "GET", json: JSONValue? = nil, headers: [String: String] = [:]) throws
        -> URLRequest
    {
        var request = URLRequest(url: configuration.url(path))
        request.httpMethod = method
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
        if let json {
            request.httpBody = Data(try json.jsonString().utf8)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    /// pytr's `_web_request`: refreshes the session when older than 290 s, then calls `path`.
    /// Throws `TRClientError.unauthorized` on 401/403 and `.httpStatus` on other errors.
    public func webRequest(_ path: String, method: String = "GET", json: JSONValue? = nil) async throws -> JSONValue {
        if sessionExpiresAt < now() {
            let (_, response) = try await send(try request("/api/v1/auth/web/session"))
            try TRSession.check(response)
            sessionExpiresAt = now().addingTimeInterval(configuration.sessionRefreshInterval)
        }
        let (data, response) = try await send(try request(path, method: method, json: json))
        try TRSession.check(response)
        return data.isEmpty ? .null : ((try? JSONValue(data: data)) ?? .null)
    }

    static func check(_ response: HTTPURLResponse) throws {
        switch response.statusCode {
        case 200..<400: return
        case 401, 403: throw TRClientError.unauthorized
        default: throw TRClientError.httpStatus(response.statusCode)
        }
    }

    // MARK: - Account

    /// Account settings (`GET /api/v2/auth/account`, pytr's `settings()`).
    public func account() async throws -> JSONValue {
        let data = try await webRequest("/api/v2/auth/account")
        if securitiesAccountNumber == nil, let number = data["securitiesAccountNumber"]?.stringValue {
            securitiesAccountNumber = number
        }
        return data
    }

    /// The securities account number, read from the account settings once.
    public func securitiesAccount() async throws -> String {
        if let securitiesAccountNumber { return securitiesAccountNumber }
        _ = try await account()
        guard let securitiesAccountNumber else { throw TRClientError.missingSecuritiesAccount }
        return securitiesAccountNumber
    }

    /// Resumes a saved session. `false` means a new login is needed (no cookies,
    /// or Trade Republic answered 401/403, in which case the cookies are dropped).
    public func resume() async throws -> Bool {
        guard !jar.isEmpty else { return false }
        do {
            _ = try await account()
            return true
        } catch TRClientError.unauthorized {
            try clearSession()
            return false
        }
    }

    /// Called by the login once confirmed: the next request refreshes the session.
    func loginCompleted() throws {
        sessionExpiresAt = .distantPast
        try persistCookies()
    }

    /// Drops cookies before a new login.
    func beginLogin() {
        jar.removeAll()
        sessionExpiresAt = .distantPast
        securitiesAccountNumber = nil
    }
}
