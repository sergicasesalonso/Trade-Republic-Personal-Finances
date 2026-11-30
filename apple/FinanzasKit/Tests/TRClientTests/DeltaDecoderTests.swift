import FinanceCore
import Foundation
import Testing

@testable import TRClient

@Suite("Websocket delta decoding")
struct DeltaDecoderTests {
    static let fixtures: URL = {
        var url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        while url.pathComponents.count > 1 {
            let candidate = url.appendingPathComponent("shared/fixtures")
            if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
            url.deleteLastPathComponent()
        }
        preconditionFailure("shared/fixtures not found")
    }()

    @Test("ws_delta.json golden cases")
    func golden() throws {
        let data = try Data(contentsOf: DeltaDecoderTests.fixtures.appendingPathComponent("ws_delta.json"))
        let cases = try JSONValue(data: data)["cases"]?.arrayValue ?? []
        #expect(!cases.isEmpty)
        for c in cases {
            let previous = try #require(c["previous"]?.stringValue)
            let delta = try #require(c["delta"]?.stringValue)
            #expect(try DeltaDecoder.apply(previous: previous, delta: delta) == c["expected"]?.stringValue, "\(delta)")
        }
    }

    @Test("inserted text is trimmed, copies clamp, bad instructions throw")
    func edges() throws {
        #expect(try DeltaDecoder.apply(previous: "abc", delta: "=1\t+++x++\t=99") == "axbc")
        #expect(try DeltaDecoder.apply(previous: "héllo", delta: "=2\t-1\t+%E2%82%AC%zz") == "hé€%zz")
        #expect(throws: DeltaDecoder.DeltaError.self) { try DeltaDecoder.apply(previous: "a", delta: "=x") }
        #expect(throws: DeltaDecoder.DeltaError.self) { try DeltaDecoder.apply(previous: "a", delta: "?1") }
    }
}
