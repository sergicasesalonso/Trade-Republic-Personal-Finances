import Foundation

/// A precompiled, case-insensitive regular expression.
///
/// `NSRegularExpression` is immutable and documented as thread-safe, so sharing
/// it across tasks is sound.
struct CompiledPattern: @unchecked Sendable {
    let regex: NSRegularExpression

    init?(_ pattern: String) {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else {
            return nil
        }
        self.regex = regex
    }

    func matches(_ text: String) -> Bool {
        regex.firstMatch(in: text, options: [], range: NSRange(text.startIndex..., in: text)) != nil
    }

    func replacing(in text: String, with template: String) -> String {
        regex.stringByReplacingMatches(
            in: text, options: [], range: NSRange(text.startIndex..., in: text), withTemplate: template)
    }
}

/// A rule the user created: a regex (or literal text) and the category it assigns.
public struct UserRule: Sendable, Hashable {
    public var pattern: String
    public var category: String

    public init(pattern: String, category: String) {
        self.pattern = pattern
        self.category = category
    }
}

/// Port of `finanzas/categories.py::categorize`.
///
/// Order: user rules > (card payments and outgoing transfers) merchant rules >
/// event type > merchant rules > fallback by sign.
public struct Categorizer: Sendable {
    private enum Matcher: Sendable {
        case regex(CompiledPattern)
        /// An invalid user regex is treated as literal, case-insensitive text.
        case literal(String)

        func matches(_ text: String) -> Bool {
            switch self {
            case .regex(let pattern): pattern.matches(text)
            case .literal(let needle): text.lowercased().contains(needle)
            }
        }
    }

    private let userMatchers: [(Matcher, String)]
    private let merchantMatchers: [(CompiledPattern, String)]
    private let eventTypes: [String: String]
    private let textFirstEventTypes: Set<String>
    private let fallback: CategorySpec.Fallback

    public init(spec: CategorySpec = .bundled, userRules: [UserRule] = []) {
        userMatchers = userRules.map { rule in
            let matcher: Matcher = CompiledPattern(rule.pattern).map(Matcher.regex) ?? .literal(rule.pattern.lowercased())
            return (matcher, rule.category)
        }
        merchantMatchers = spec.merchantRules.compactMap { rule in
            CompiledPattern(rule.pattern).map { ($0, rule.category) }
        }
        eventTypes = spec.eventTypes
        textFirstEventTypes = spec.textFirstEventTypes
        fallback = spec.fallback
    }

    /// Returns the category of a movement.
    public func categorize(title: String?, eventType: String?, amount: Double?) -> String {
        let text = title ?? ""
        for (matcher, category) in userMatchers where matcher.matches(text) {
            return category
        }

        let type = (eventType ?? "").uppercased()
        if textFirstEventTypes.contains(type), let category = merchantCategory(for: text) {
            return category
        }
        if let category = eventTypes[type] {
            return category
        }
        if let category = merchantCategory(for: text) {
            return category
        }

        if let amount, amount > 0 {
            return fallback.positive
        }
        return fallback.negative
    }

    /// The first default merchant rule that matches `text`.
    public func merchantCategory(for text: String) -> String? {
        merchantMatchers.first { $0.0.matches(text) }?.1
    }
}

/// Applies the spec's `merchantNormalization` steps to a title.
public struct MerchantNormalizer: Sendable {
    private let steps: [(CompiledPattern, String)]

    public init(spec: CategorySpec = .bundled) {
        steps = spec.merchantNormalization.compactMap { step in
            CompiledPattern(step.pattern).map { ($0, MerchantNormalizer.template(fromPython: step.replacement)) }
        }
    }

    /// Runs every step in order and trims the result. Without steps it only trims.
    public func normalize(_ title: String) -> String {
        var text = title
        for (pattern, template) in steps {
            text = pattern.replacing(in: text, with: template)
        }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// Converts a Python `re.sub` replacement (`\1`, `\g<1>`) into an
    /// `NSRegularExpression` template (`$1`), escaping literal `$`.
    static func template(fromPython replacement: String) -> String {
        var out = ""
        var chars = Array(replacement)[...]
        while let c = chars.popFirst() {
            switch c {
            case "$":
                out += "\\$"
            case "\\":
                guard let next = chars.first else {
                    out += "\\\\"
                    continue
                }
                if next.isASCII, next.isNumber {
                    var digits = ""
                    while let d = chars.first, d.isASCII, d.isNumber, digits.count < 2 {
                        digits.append(d)
                        chars.removeFirst()
                    }
                    out += "$" + digits
                } else if next == "g", chars.dropFirst().first == "<",
                    let close = chars.firstIndex(of: ">")
                {
                    let name = String(chars[chars.index(chars.startIndex, offsetBy: 2)..<close])
                    chars = chars[chars.index(after: close)...]
                    out += Int(name) != nil ? "$" + name : "${" + name + "}"
                } else {
                    chars.removeFirst()
                    switch next {
                    case "n": out += "\n"
                    case "t": out += "\t"
                    case "\\": out += "\\\\"
                    default: out += "\\\\" + String(next)
                    }
                }
            default:
                out.append(c)
            }
        }
        return out
    }
}
