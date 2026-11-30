import Foundation
import Security

/// What the app keeps in the Keychain.
public enum SecureStoreKey: String, Sendable, CaseIterable {
    case phoneNumber = "phone-number"
    case pin
    /// The web session cookies (JSON).
    case cookies
    /// `stableDeviceId` of the device info header.
    case deviceID = "device-id"
}

/// Secret storage. `KeychainStore` is the real one; tests use `InMemorySecureStore`.
public protocol SecureStore: Sendable {
    func data(for key: SecureStoreKey) throws -> Data?
    /// Stores `data`, or deletes the entry when `data` is `nil`.
    func setData(_ data: Data?, for key: SecureStoreKey) throws
}

extension SecureStore {
    public func string(for key: SecureStoreKey) throws -> String? {
        try data(for: key).map { String(decoding: $0, as: UTF8.self) }
    }

    public func setString(_ value: String?, for key: SecureStoreKey) throws {
        try setData(value.map { Data($0.utf8) }, for: key)
    }

    /// Deletes every entry (logout).
    public func removeAll() throws {
        for key in SecureStoreKey.allCases { try setData(nil, for: key) }
    }

    /// The saved phone number and PIN, if both exist.
    public func credentials() throws -> (phoneNumber: String, pin: String)? {
        guard let phone = try string(for: .phoneNumber), let pin = try string(for: .pin) else { return nil }
        return (phone, pin)
    }

    public func saveCredentials(phoneNumber: String, pin: String) throws {
        try setString(phoneNumber, for: .phoneNumber)
        try setString(pin, for: .pin)
    }

    /// A random 128-character hex id, created once and kept for this installation.
    public func stableDeviceID() throws -> String {
        if let existing = try string(for: .deviceID), existing.count == 128 { return existing }
        var generator = SystemRandomNumberGenerator()
        let id = (0..<64).map { _ in String(format: "%02x", UInt8.random(in: .min ... .max, using: &generator)) }.joined()
        try setString(id, for: .deviceID)
        return id
    }
}

/// Thread-safe in-memory store for tests and previews.
public final class InMemorySecureStore: SecureStore, @unchecked Sendable {
    private let lock = NSLock()
    private var values: [SecureStoreKey: Data] = [:]

    public init(_ initial: [SecureStoreKey: String] = [:]) {
        values = initial.mapValues { Data($0.utf8) }
    }

    public func data(for key: SecureStoreKey) throws -> Data? {
        lock.withLock { values[key] }
    }

    public func setData(_ data: Data?, for key: SecureStoreKey) throws {
        lock.withLock { values[key] = data }
    }
}

/// Generic-password Keychain items, readable only on this device after the first unlock.
public struct KeychainStore: SecureStore {
    public struct KeychainError: Error, Equatable, CustomStringConvertible {
        public let status: OSStatus
        public var description: String {
            (SecCopyErrorMessageString(status, nil) as String?) ?? "Keychain error \(status)"
        }
    }

    public let service: String
    public let accessGroup: String?
    /// Use the data-protection keychain on macOS (needs a signed app; off in command-line tests).
    public let useDataProtectionKeychain: Bool

    public init(service: String = "com.finanzas.traderepublic", accessGroup: String? = nil, useDataProtectionKeychain: Bool = true) {
        self.service = service
        self.accessGroup = accessGroup
        self.useDataProtectionKeychain = useDataProtectionKeychain
    }

    private func query(_ key: SecureStoreKey) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: key.rawValue,
        ]
        if let accessGroup { query[kSecAttrAccessGroup as String] = accessGroup }
        if useDataProtectionKeychain { query[kSecUseDataProtectionKeychain as String] = true }
        return query
    }

    public func data(for key: SecureStoreKey) throws -> Data? {
        var query = query(key)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        switch status {
        case errSecSuccess: return result as? Data
        case errSecItemNotFound: return nil
        default: throw KeychainError(status: status)
        }
    }

    public func setData(_ data: Data?, for key: SecureStoreKey) throws {
        let base = query(key)
        guard let data else {
            let status = SecItemDelete(base as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
            return
        }
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        var status = SecItemUpdate(base as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(base.merging(attributes) { _, new in new } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }
}
