import FinanceCore
import Foundation

/// Loads the golden vectors in `shared/fixtures`, shared with the Python tests.
enum SharedFixtures {
    /// Walks up from this file until it finds the repository's `shared/fixtures`.
    static let directory: URL = {
        var url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        while url.pathComponents.count > 1 {
            let candidate = url.appendingPathComponent("shared/fixtures")
            if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
            url.deleteLastPathComponent()
        }
        preconditionFailure("shared/fixtures not found above \(#filePath)")
    }()

    static func exists(_ name: String) -> Bool {
        FileManager.default.fileExists(atPath: directory.appendingPathComponent(name).path)
    }

    /// The `cases` array of a fixture file.
    static func cases(_ name: String) throws -> [JSONValue] {
        let data = try Data(contentsOf: directory.appendingPathComponent(name))
        return try JSONValue(data: data)["cases"]?.arrayValue ?? []
    }

    /// Python's `math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)`.
    static func close(_ a: Double?, _ b: Double?) -> Bool {
        switch (a, b) {
        case (nil, nil): true
        case let (a?, b?): abs(a - b) <= max(1e-9 * max(abs(a), abs(b)), 1e-6)
        default: false
        }
    }
}
