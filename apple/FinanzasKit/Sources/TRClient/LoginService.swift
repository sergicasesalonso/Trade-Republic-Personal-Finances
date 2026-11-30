import FinanceCore
import Foundation

/// A started login: what the user has to do next.
public struct LoginChallenge: Sendable, Hashable {
    public var processID: String
    /// `requiredAction` of the login process (e.g. `AUTHENTICATOR_VERIFICATION`).
    public var requiredAction: String?
    /// Seconds the user has to confirm (`countdownInSeconds + 1`, 121 when missing).
    public var countdownSeconds: Int

    /// The account confirms with an authenticator code instead of the mobile app.
    public var needsAuthenticator: Bool { requiredAction == "AUTHENTICATOR_VERIFICATION" }
}

/// Progress while waiting for the confirmation in the Trade Republic app.
public enum LoginStatus: Sendable, Hashable {
    case pending(secondsLeft: Int)
    case confirmed
}

/// The v2 web login (`/api/v2/auth/web/login`), a port of pytr 0.4.10.
///
/// 1. `start(phoneNumber:pin:)` posts the credentials and reads the login process.
/// 2. Then either `submitAuthenticatorCode(_:)` when `needsAuthenticator`, or
///    iterate `confirmationUpdates()` until the user confirms in the mobile app.
///
/// On success the session cookies are saved in the `SecureStore`.
public actor LoginService {
    private let session: TRSession
    private let now: @Sendable () -> Date
    private var challenge: LoginChallenge?

    public init(session: TRSession, now: @escaping @Sendable () -> Date = { Date() }) {
        self.session = session
        self.now = now
    }

    private var configuration: TRConfiguration { session.configuration }

    /// Posts phone number and PIN and reads the login process.
    public func start(phoneNumber: String, pin: String) async throws -> LoginChallenge {
        await session.beginLogin()
        challenge = nil
        let headers = try await session.loginHeaders()
        let request = try await session.request(
            "/api/v2/auth/web/login", method: "POST", json: ["phoneNumber": .string(phoneNumber), "pin": .string(pin)],
            headers: headers)
        let (data, response) = try await session.send(request)
        if response.statusCode == 405, (response.value(forHTTPHeaderField: "Server") ?? "").lowercased().contains("awselb") {
            throw TRLoginError.blockedByFirewall
        }
        try LoginService.raiseForLoginError(data: data, response: response)

        let body = (try? JSONValue(data: data)) ?? .null
        guard let processValue = body["processId"] else {
            if let errors = body["errors"], !errors.isNull {
                throw TRLoginError.server(code: TRClientError.message(from: body))
            }
            throw TRLoginError.missingProcessID
        }
        guard let processID = processValue.stringValue else { throw TRLoginError.completedWithoutConfirmation }

        // The second factor is on the login process, not in the login response.
        let process = try? await readProcess(processID)
        let countdown = Int(body["countdownInSeconds"]?.doubleValue ?? 120) + 1
        let started = LoginChallenge(
            processID: processID, requiredAction: process?["requiredAction"]?.stringValue, countdownSeconds: countdown)
        challenge = started
        return started
    }

    /// Completes a login that needs an authenticator code.
    public func submitAuthenticatorCode(_ code: String) async throws {
        guard let challenge else { throw TRLoginError.notStarted }
        guard !code.isEmpty else { throw TRLoginError.authenticatorCodeRequired }
        let request = try await session.request(
            "/api/v2/auth/web/login/processes/\(challenge.processID)/authenticator-verification", method: "POST",
            json: ["code": .string(code)], headers: try await session.loginHeaders())
        let (data, response) = try await session.send(request)
        try LoginService.raiseForLoginError(data: data, response: response)
        try await finish()
    }

    /// Polls the login process until it is confirmed in the mobile app.
    ///
    /// Yields `.pending` after each poll and `.confirmed` at the end, then finishes.
    /// Throws `TRLoginError.timedOut` past the process deadline and
    /// `.unexpectedStatus` when the process ends otherwise. Cancelling the
    /// iteration stops polling.
    public nonisolated func confirmationUpdates() -> AsyncThrowingStream<LoginStatus, any Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    try await self.poll(continuation)
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    /// Waits for the confirmation without reporting progress.
    public func awaitConfirmation() async throws {
        for try await _ in confirmationUpdates() {}
    }

    private func poll(_ continuation: AsyncThrowingStream<LoginStatus, any Error>.Continuation) async throws {
        guard let challenge else { throw TRLoginError.notStarted }
        var process = try await readProcess(challenge.processID)
        let deadline = deadline(of: process)
        while true {
            try Task.checkCancellation()
            let status = process["status"]?.stringValue ?? ""
            if status == "CONFIRMED" || status == "COMPLETED" {
                try await finish()
                continuation.yield(.confirmed)
                return
            }
            guard status == "PENDING" else { throw TRLoginError.unexpectedStatus(status) }
            let remaining = deadline.timeIntervalSince(now())
            guard remaining > 0 else { throw TRLoginError.timedOut }
            continuation.yield(.pending(secondsLeft: Int(remaining.rounded(.up))))
            try await Task.sleep(for: min(configuration.loginPollInterval, .milliseconds(Int(remaining * 1000))))
            process = try await readProcess(challenge.processID)
        }
    }

    private func finish() async throws {
        try await session.loginCompleted()
        challenge = nil
    }

    /// `GET /api/v2/auth/web/login/processes/{id}`.
    private func readProcess(_ processID: String) async throws -> JSONValue {
        let request = try await session.request(
            "/api/v2/auth/web/login/processes/\(processID)", headers: try await session.loginHeaders())
        let (data, response) = try await session.send(request)
        try LoginService.raiseForLoginError(data: data, response: response)
        return (try? JSONValue(data: data)) ?? .null
    }

    /// `expiresAt` as a date (milliseconds or seconds since 1970, or ISO 8601),
    /// falling back to a fixed window.
    func deadline(of process: JSONValue) -> Date {
        switch process["expiresAt"] {
        case .number(let value)?:
            return Date(timeIntervalSince1970: value > 1e11 ? value / 1000 : value)
        case .string(let text)?:
            if let date = ISOTimestamp.parse(text, timeZone: TimeZone(identifier: "UTC")!) { return date }
        default:
            break
        }
        return now().addingTimeInterval(configuration.loginFallbackWindow)
    }

    /// Throws the readable error for a failed login call, keeping the process id out of it.
    static func raiseForLoginError(data: Data, response: HTTPURLResponse) throws {
        guard response.statusCode >= 400 else { return }
        if let code = (try? JSONValue(data: data))?["errors"]?[0]?["errorCode"]?.stringValue {
            throw TRLoginError(code: code)
        }
        throw TRLoginError.httpStatus(response.statusCode)
    }
}
