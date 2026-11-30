import Foundation

/// Applies the `D` (delta) messages of the Trade Republic websocket, a port of
/// pytr's `_calculate_delta`.
///
/// The delta is tab-separated: `=n` copies `n` characters of the previous
/// answer, `-n` skips `n`, and `+text` inserts URL-encoded text (`+` is a
/// space). Like pytr, inserted text is trimmed and positions count Unicode
/// scalars (Python code points).
public enum DeltaDecoder {
    public enum DeltaError: Error, Equatable {
        case invalidInstruction(String)
    }

    public static func apply(previous: String, delta: String) throws -> String {
        let source = Array(previous.unicodeScalars)
        var index = 0
        var result = String.UnicodeScalarView()
        for instruction in delta.split(separator: "\t", omittingEmptySubsequences: true) {
            guard let sign = instruction.first else { continue }
            switch sign {
            case "+":
                let text = decodePlus(String(instruction)).trimmingCharacters(in: .whitespacesAndNewlines)
                result.append(contentsOf: text.unicodeScalars)
            case "=", "-":
                guard let count = Int(instruction.dropFirst()), count >= 0 else {
                    throw DeltaError.invalidInstruction(String(instruction))
                }
                if sign == "=" {
                    let start = min(index, source.count)
                    let end = min(index + count, source.count)
                    result.append(contentsOf: source[start..<end])
                }
                index += count
            default:
                throw DeltaError.invalidInstruction(String(instruction))
            }
        }
        return String(result)
    }

    /// Python's `urllib.parse.unquote_plus`: `+` → space, `%XX` → byte, invalid
    /// UTF-8 replaced, malformed escapes kept literally.
    static func decodePlus(_ text: String) -> String {
        let bytes = Array(text.utf8)
        var out: [UInt8] = []
        out.reserveCapacity(bytes.count)
        var i = 0
        while i < bytes.count {
            let byte = bytes[i]
            if byte == UInt8(ascii: "+") {
                out.append(UInt8(ascii: " "))
            } else if byte == UInt8(ascii: "%"), i + 2 < bytes.count,
                let high = hexValue(bytes[i + 1]), let low = hexValue(bytes[i + 2])
            {
                out.append(high << 4 | low)
                i += 2
            } else {
                out.append(byte)
            }
            i += 1
        }
        return String(decoding: out, as: UTF8.self)
    }

    private static func hexValue(_ byte: UInt8) -> UInt8? {
        switch byte {
        case UInt8(ascii: "0")...UInt8(ascii: "9"): byte - UInt8(ascii: "0")
        case UInt8(ascii: "a")...UInt8(ascii: "f"): byte - UInt8(ascii: "a") + 10
        case UInt8(ascii: "A")...UInt8(ascii: "F"): byte - UInt8(ascii: "A") + 10
        default: nil
        }
    }
}
