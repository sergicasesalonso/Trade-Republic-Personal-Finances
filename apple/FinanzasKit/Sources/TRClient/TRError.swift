import FinanceCore
import Foundation

/// Errors of the v2 web login (pytr's `LOGIN_ERRORS` plus the flow's own failures).
public enum TRLoginError: Error, Sendable, Equatable, LocalizedError {
    /// `PROCESS_GONE`
    case processGone
    /// `ALREADY_PROCESSED`
    case alreadyProcessed
    /// `NOT_FOUND`
    case notFound
    /// `TOO_MANY_REQUESTS`
    case tooManyRequests
    /// `VALIDATION_CODE_INVALID`
    case invalidCode
    /// `VALIDATION_CODE_ALREADY_USED`
    case codeAlreadyUsed
    /// Another `errorCode` the server answered with.
    case server(code: String)
    /// An HTTP error without a readable error code.
    case httpStatus(Int)
    /// The AWS load balancer blocked the request before it reached Trade Republic.
    case blockedByFirewall
    /// The login answer had no `processId`.
    case missingProcessID
    /// Trade Republic finished the login without a confirmation step.
    case completedWithoutConfirmation
    /// The account needs an authenticator code and none was given.
    case authenticatorCodeRequired
    /// `submitAuthenticatorCode` or `confirmationUpdates` before `start`.
    case notStarted
    /// The login process ended in a status other than confirmed.
    case unexpectedStatus(String)
    /// The login was not confirmed in the app in time.
    case timedOut

    /// Maps a server `errorCode` to its error.
    public init(code: String) {
        switch code {
        case "PROCESS_GONE": self = .processGone
        case "ALREADY_PROCESSED": self = .alreadyProcessed
        case "NOT_FOUND": self = .notFound
        case "TOO_MANY_REQUESTS": self = .tooManyRequests
        case "VALIDATION_CODE_INVALID": self = .invalidCode
        case "VALIDATION_CODE_ALREADY_USED": self = .codeAlreadyUsed
        default: self = .server(code: code)
        }
    }

    public var errorDescription: String? {
        switch self {
        case .processGone: "La solicitud de inicio de sesión ha caducado. Vuelve a empezar."
        case .alreadyProcessed: "La solicitud de inicio de sesión se ha rechazado o ya se ha usado."
        case .notFound: "Trade Republic no reconoce esta solicitud de inicio de sesión."
        case .tooManyRequests: "Demasiados intentos. Espera un poco antes de volver a intentarlo."
        case .invalidCode: "El código del autenticador no es correcto."
        case .codeAlreadyUsed: "Ese código del autenticador ya se ha usado."
        case .server(let code): "No se ha podido iniciar sesión: \(code)."
        case .httpStatus(let status): "No se ha podido iniciar sesión (error \(status))."
        case .blockedByFirewall:
            "El cortafuegos de Trade Republic ha bloqueado la petición. Inténtalo de nuevo más tarde."
        case .missingProcessID: "Trade Republic no ha devuelto una solicitud de inicio de sesión."
        case .completedWithoutConfirmation: "Trade Republic ha completado el inicio de sesión sin pedir confirmación."
        case .authenticatorCodeRequired: "Esta cuenta necesita un código de tu app de autenticación."
        case .notStarted: "Primero hay que iniciar el proceso de inicio de sesión."
        case .unexpectedStatus(let status): "Estado inesperado del inicio de sesión: \(status)."
        case .timedOut: "No se ha confirmado el inicio de sesión a tiempo."
        }
    }
}

/// Errors of the REST calls and the websocket.
public enum TRClientError: Error, Sendable, Equatable, LocalizedError {
    /// 401/403 or an authentication error on the websocket: a new login is needed.
    case unauthorized
    case httpStatus(Int)
    case invalidResponse
    /// The websocket handshake did not answer `connected`.
    case handshakeFailed(String)
    /// The websocket is closed or was lost and could not reconnect.
    case connectionClosed
    /// No answer within the request timeout.
    case timeout
    /// An `E` message for a subscription.
    case subscriptionFailed(payload: JSONValue)
    /// A subscription ended (`C`) before answering.
    case subscriptionClosed
    /// The account settings have no securities account number.
    case missingSecuritiesAccount

    public var errorDescription: String? {
        switch self {
        case .unauthorized: "La sesión de Trade Republic ha caducado. Vuelve a iniciar sesión."
        case .httpStatus(let status): "Trade Republic ha respondido con un error (\(status))."
        case .invalidResponse: "Trade Republic ha enviado una respuesta que no se entiende."
        case .handshakeFailed: "No se ha podido conectar con Trade Republic."
        case .connectionClosed: "Se ha perdido la conexión con Trade Republic."
        case .timeout: "Trade Republic no ha respondido a tiempo."
        case .subscriptionFailed(let payload):
            "Trade Republic ha devuelto un error: \(TRClientError.message(from: payload))."
        case .subscriptionClosed: "Trade Republic ha cerrado la consulta sin responder."
        case .missingSecuritiesAccount: "No se encuentra la cuenta de valores."
        }
    }

    /// Whether the error means the session is no longer valid.
    public var requiresLogin: Bool {
        switch self {
        case .unauthorized: return true
        case .subscriptionFailed(let payload):
            let text = TRClientError.message(from: payload).uppercased()
            return text.contains("AUTHENTICATION") || text.contains("UNAUTHORIZED")
        default: return false
        }
    }

    static func message(from payload: JSONValue) -> String {
        let first = payload["errors"]?[0]
        return first?["errorCode"]?.stringValue ?? first?["errorMessage"]?.stringValue
            ?? payload["message"]?.stringValue ?? (try? payload.jsonString()) ?? "?"
    }
}
