import Foundation

/// Endpoints, client identity and timings of the Trade Republic web protocol (pytr 0.4.10).
public struct TRConfiguration: Sendable {
    public var apiBaseURL: URL
    public var webSocketURL: URL
    /// Build version of the web frontend sent on every v2 login call (`X-TR-App-Version`).
    /// It moves with each frontend deployment; bump it when Trade Republic rejects stale versions.
    public var appVersion: String
    /// `X-Tr-Platform` of the web frontend's API client.
    public var platform: String
    /// Language of the answers (`Accept-Language`, websocket `locale`).
    public var locale: String
    /// A desktop Chrome user agent; `browserVersion` in the device info is read from it.
    public var userAgent: String
    public var operatingSystem: String
    public var operatingSystemVersion: String
    public var screen: String
    public var numberOfCores: Int
    public var timeZone: TimeZone
    /// The web session is refreshed when older than this (pytr: 290 s).
    public var sessionRefreshInterval: TimeInterval
    /// Pause between polls while waiting for the login to be confirmed in the app.
    public var loginPollInterval: Duration
    /// Fallback login window when the process has no `expiresAt` (the web frontend uses 120 s).
    public var loginFallbackWindow: TimeInterval
    /// Timeout of a single websocket request (first answer of a subscription).
    public var requestTimeout: Duration
    /// Reconnection attempts after the websocket drops with live subscriptions.
    public var maxReconnectAttempts: Int
    /// Base delay between reconnection attempts (doubles each time).
    public var reconnectDelay: Duration

    public init(
        apiBaseURL: URL = URL(string: "https://api.traderepublic.com")!,
        webSocketURL: URL = URL(string: "wss://api.traderepublic.com")!,
        appVersion: String = "2.2631.13",
        platform: String = "web-pro",
        locale: String = "es",
        userAgent: String =
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
        operatingSystem: String = "Mac OS",
        operatingSystemVersion: String = "10.15.7",
        screen: String = "1920x1080x24",
        numberOfCores: Int = ProcessInfo.processInfo.activeProcessorCount,
        timeZone: TimeZone = .current,
        sessionRefreshInterval: TimeInterval = 290,
        loginPollInterval: Duration = .seconds(2),
        loginFallbackWindow: TimeInterval = 120,
        requestTimeout: Duration = .seconds(10),
        maxReconnectAttempts: Int = 3,
        reconnectDelay: Duration = .seconds(1)
    ) {
        self.apiBaseURL = apiBaseURL
        self.webSocketURL = webSocketURL
        self.appVersion = appVersion
        self.platform = platform
        self.locale = locale
        self.userAgent = userAgent
        self.operatingSystem = operatingSystem
        self.operatingSystemVersion = operatingSystemVersion
        self.screen = screen
        self.numberOfCores = numberOfCores
        self.timeZone = timeZone
        self.sessionRefreshInterval = sessionRefreshInterval
        self.loginPollInterval = loginPollInterval
        self.loginFallbackWindow = loginFallbackWindow
        self.requestTimeout = requestTimeout
        self.maxReconnectAttempts = maxReconnectAttempts
        self.reconnectDelay = reconnectDelay
    }

    func url(_ path: String) -> URL {
        URL(string: path, relativeTo: apiBaseURL)!.absoluteURL
    }
}
