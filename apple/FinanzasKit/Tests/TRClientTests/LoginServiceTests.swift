import FinanceCore
import Foundation
import Testing

@testable import TRClient

extension MockServer.Recorded {
    func header(_ name: String) -> String? {
        headers.first { $0.key.lowercased() == name.lowercased() }?.value
    }
}

@Suite("Login (v2 web)")
struct LoginServiceTests {
    struct Harness {
        let server = MockServer()
        let store = InMemorySecureStore()
        let session: TRSession
        let login: LoginService

        init() {
            session = TRSession(configuration: server.configuration, secureStore: store, urlSession: server.urlSession)
            login = LoginService(session: session)
        }
    }

    @Test("confirmation in the app: headers, polling and saved cookies")
    func confirmedInApp() async throws {
        let h = Harness()
        h.server.on("POST /api/v2/auth/web/login", json: ["processId": "p1", "countdownInSeconds": 60])
        let process = "/api/v2/auth/web/login/processes/p1"
        h.server.on("GET \(process)", json: ["status": "PENDING", "expiresAt": "2099-01-01T00:00:00.000Z"])
        h.server.on("GET \(process)", json: ["status": "PENDING", "expiresAt": "2099-01-01T00:00:00.000Z"])
        h.server.on(
            "GET \(process)", json: ["status": "CONFIRMED"],
            headers: ["Set-Cookie": "tr_session=abc; Path=/; Secure; HttpOnly"])

        let challenge = try await h.login.start(phoneNumber: "+34600000000", pin: "1234")
        #expect(challenge.processID == "p1")
        #expect(challenge.countdownSeconds == 61)
        #expect(!challenge.needsAuthenticator)

        var statuses: [LoginStatus] = []
        for try await status in h.login.confirmationUpdates() { statuses.append(status) }
        #expect(statuses.count == 2)
        #expect(statuses.last == .confirmed)
        if case .pending(let left) = statuses.first { #expect(left > 1000) } else { Issue.record("expected pending") }

        #expect(await h.session.hasSession)
        let saved = try #require(try h.store.string(for: .cookies))
        #expect(saved.contains("tr_session"))

        let post = try #require(h.server.requests(to: "POST /api/v2/auth/web/login").first)
        #expect(post.body == ["phoneNumber": "+34600000000", "pin": "1234"])
        #expect(post.header("X-TR-App-Version") == "2.2631.13")
        #expect(post.header("X-Tr-Platform") == "web-pro")
        #expect(post.header("Accept-Language") == "es")
        #expect(post.header("User-Agent")?.contains("Chrome/146") == true)
        let encoded = try #require(post.header("X-TR-Device-Info"))
        let device = try JSONValue(data: try #require(Data(base64Encoded: encoded)))
        let deviceID = try #require(device["stableDeviceId"]?.stringValue)
        #expect(deviceID.count == 128)
        let isHex = deviceID.allSatisfy { $0.isHexDigit }
        #expect(isHex)
        #expect(device["browser"] == "Chrome")
        #expect(device["browserVersion"] == "146.0.0.0")
        #expect(device["timezone"] == "Europe/Madrid")
        let madrid = TimeZone(identifier: "Europe/Madrid")!
        let offset = device["timezoneOffset"]?.doubleValue ?? 0
        #expect([-60.0, -120.0].contains(offset))
        #expect(offset == Double(-madrid.secondsFromGMT() / 60))
        #expect(device["preferredLanguages"] == ["es"])
        #expect(device["screen"] == "1920x1080x24")
        #expect(try h.store.string(for: .deviceID) == deviceID)

        // Every login call carries the same device id.
        for request in h.server.requests {
            #expect(request.header("X-TR-Device-Info") == encoded)
        }
    }

    @Test("authenticator code: wrong code, then the right one")
    func authenticator() async throws {
        let h = Harness()
        h.server.on("POST /api/v2/auth/web/login", json: ["processId": "p2"])
        h.server.on(
            "GET /api/v2/auth/web/login/processes/p2",
            json: ["status": "PENDING", "requiredAction": "AUTHENTICATOR_VERIFICATION"])
        let verify = "POST /api/v2/auth/web/login/processes/p2/authenticator-verification"
        h.server.on(verify, status: 400, json: ["errors": [["errorCode": "VALIDATION_CODE_INVALID"]]])
        h.server.on(verify, json: [:], headers: ["Set-Cookie": "tr_session=xyz; Path=/; Secure"])

        let challenge = try await h.login.start(phoneNumber: "+34600000000", pin: "1234")
        #expect(challenge.needsAuthenticator)
        #expect(challenge.countdownSeconds == 121)

        do {
            try await h.login.submitAuthenticatorCode("000000")
            Issue.record("expected an error")
        } catch let error as TRLoginError {
            #expect(error == .invalidCode)
            #expect(error.errorDescription == "El código del autenticador no es correcto.")
        }
        try await h.login.submitAuthenticatorCode("123456")
        #expect(h.server.requests(to: verify).last?.body == ["code": "123456"])
        #expect(try h.store.string(for: .cookies)?.contains("xyz") == true)
    }

    @Test("an expired process stops waiting")
    func expiry() async throws {
        let h = Harness()
        h.server.on("POST /api/v2/auth/web/login", json: ["processId": "p3"])
        h.server.on("GET /api/v2/auth/web/login/processes/p3", json: ["status": "PENDING", "expiresAt": 1_000_000_000_000])
        _ = try await h.login.start(phoneNumber: "+34600000000", pin: "1234")
        await #expect(throws: TRLoginError.timedOut) { try await h.login.awaitConfirmation() }
        #expect(await !h.session.hasSession)
    }

    @Test("a rejected process is reported")
    func rejected() async throws {
        let h = Harness()
        h.server.on("POST /api/v2/auth/web/login", json: ["processId": "p4"])
        h.server.on("GET /api/v2/auth/web/login/processes/p4", json: ["status": "REJECTED"])
        _ = try await h.login.start(phoneNumber: "+34600000000", pin: "1234")
        await #expect(throws: TRLoginError.unexpectedStatus("REJECTED")) { try await h.login.awaitConfirmation() }
    }

    static let errorCases: [(Int, JSONValue, [String: String], TRLoginError)] = [
        (429, ["errors": [["errorCode": "TOO_MANY_REQUESTS"]]], [:], .tooManyRequests),
        (400, ["errors": [["errorCode": "PROCESS_GONE"]]], [:], .processGone),
        (409, ["errors": [["errorCode": "SOMETHING_NEW"]]], [:], .server(code: "SOMETHING_NEW")),
        (500, .null, [:], .httpStatus(500)),
        (405, .null, ["Server": "awselb/2.0"], .blockedByFirewall),
        (200, ["countdownInSeconds": 60], [:], .missingProcessID),
        (200, ["processId": nil], [:], .completedWithoutConfirmation),
    ]

    @Test("login errors map to typed errors", arguments: LoginServiceTests.errorCases)
    func errors(status: Int, json: JSONValue, headers: [String: String], expected: TRLoginError) async throws {
        let h = Harness()
        h.server.on("POST /api/v2/auth/web/login", status: status, json: json.isNull ? nil : json, headers: headers)
        await #expect(throws: expected) { try await h.login.start(phoneNumber: "+34600000000", pin: "1234") }
    }

    @Test("every error code has a Spanish message")
    func messages() {
        let table: [String: TRLoginError] = [
            "PROCESS_GONE": .processGone, "ALREADY_PROCESSED": .alreadyProcessed, "NOT_FOUND": .notFound,
            "TOO_MANY_REQUESTS": .tooManyRequests, "VALIDATION_CODE_INVALID": .invalidCode,
            "VALIDATION_CODE_ALREADY_USED": .codeAlreadyUsed,
        ]
        for (code, error) in table {
            #expect(TRLoginError(code: code) == error)
            #expect(error.errorDescription?.isEmpty == false)
        }
        #expect(TRLoginError.alreadyProcessed.errorDescription == "La solicitud de inicio de sesión se ha rechazado o ya se ha usado.")
    }

    @Test("submitting a code before starting fails")
    func notStarted() async {
        let h = Harness()
        await #expect(throws: TRLoginError.notStarted) { try await h.login.submitAuthenticatorCode("1") }
        await #expect(throws: TRLoginError.notStarted) { try await h.login.awaitConfirmation() }
    }
}

@Suite("Web session")
struct TRSessionTests {
    static let cookie = StoredCookie(name: "tr_session", value: "abc", domain: "placeholder", secure: true)

    func makeSession(_ server: MockServer, clock: TestClock = TestClock(), cookies: Bool = true) throws -> (TRSession, InMemorySecureStore) {
        let store = InMemorySecureStore()
        if cookies {
            var cookie = TRSessionTests.cookie
            cookie.domain = server.host
            try store.setData(try JSONEncoder().encode([cookie]), for: .cookies)
        }
        let session = TRSession(
            configuration: server.configuration, secureStore: store, urlSession: server.urlSession, now: clock.closure)
        return (session, store)
    }

    @Test("resume without cookies needs a login and makes no request")
    func noCookies() async throws {
        let server = MockServer()
        let (session, _) = try makeSession(server, cookies: false)
        #expect(try await session.resume() == false)
        #expect(server.requests.isEmpty)
    }

    @Test("resume refreshes the session and reads the account")
    func resume() async throws {
        let server = MockServer()
        server.on("GET /api/v1/auth/web/session", json: [:])
        server.on("GET /api/v2/auth/account", json: ["securitiesAccountNumber": "SA-1"])
        let (session, _) = try makeSession(server)
        #expect(try await session.resume())
        #expect(try await session.securitiesAccount() == "SA-1")
        #expect(server.requests.map(\.path) == ["/api/v1/auth/web/session", "/api/v2/auth/account"])
        #expect(server.requests.map { $0.header("Cookie") } == ["tr_session=abc", "tr_session=abc"])
        let headers = await session.webSocketHeaders()
        #expect(headers["Cookie"] == "tr_session=abc")
    }

    @Test("401 or 403 means login again and drops the cookies", arguments: [401, 403])
    func unauthorized(status: Int) async throws {
        let server = MockServer()
        server.on("GET /api/v1/auth/web/session", json: [:])
        server.on("GET /api/v2/auth/account", status: status)
        let (session, store) = try makeSession(server)
        #expect(try await session.resume() == false)
        #expect(try store.data(for: .cookies) == nil)
        #expect(await !session.hasSession)
    }

    @Test("other errors are thrown")
    func serverError() async throws {
        let server = MockServer()
        server.on("GET /api/v1/auth/web/session", status: 503)
        let (session, _) = try makeSession(server)
        await #expect(throws: TRClientError.httpStatus(503)) { try await session.resume() }
    }

    @Test("the session is refreshed only when older than 290 s")
    func refresh() async throws {
        let server = MockServer()
        server.on("GET /api/v1/auth/web/session", json: [:], headers: ["Set-Cookie": "tr_refresh=1; Path=/"])
        server.on("GET /api/v2/auth/account", json: [:])
        let clock = TestClock()
        let (session, store) = try makeSession(server, clock: clock)
        _ = try await session.account()
        clock.advance(200)
        _ = try await session.account()
        #expect(server.requests(to: "GET /api/v1/auth/web/session").count == 1)
        clock.advance(100)
        _ = try await session.account()
        #expect(server.requests(to: "GET /api/v1/auth/web/session").count == 2)
        // Cookies set by the refresh are kept and persisted.
        #expect(server.requests.last?.header("Cookie") == "tr_session=abc; tr_refresh=1")
        #expect(try store.string(for: .cookies)?.contains("tr_refresh") == true)
    }
}

@Suite("Secure store contract")
struct SecureStoreTests {
    static let keychainEnabled = ProcessInfo.processInfo.environment["FINANZAS_KEYCHAIN_TESTS"] == "1"

    func exercise(_ store: any SecureStore) throws {
        try store.removeAll()
        #expect(try store.string(for: .pin) == nil)
        #expect(try store.credentials() == nil)
        try store.saveCredentials(phoneNumber: "+34600000000", pin: "1234")
        #expect(try store.credentials()?.pin == "1234")
        try store.setString("5678", for: .pin)
        #expect(try store.string(for: .pin) == "5678")
        let id = try store.stableDeviceID()
        #expect(id.count == 128)
        #expect(try store.stableDeviceID() == id)
        try store.setString(nil, for: .pin)
        #expect(try store.string(for: .pin) == nil)
        try store.removeAll()
        #expect(try store.string(for: .deviceID) == nil)
    }

    @Test("in-memory store")
    func inMemory() throws {
        try exercise(InMemorySecureStore())
    }

    @Test("Keychain store", .enabled(if: SecureStoreTests.keychainEnabled))
    func keychain() throws {
        try exercise(KeychainStore(service: "finanzas.tests.\(UUID().uuidString)", useDataProtectionKeychain: false))
    }
}
