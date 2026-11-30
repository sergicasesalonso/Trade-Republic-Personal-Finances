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

    /// Capture group 1 of the first match.
    func firstGroup(in text: String) -> String? {
        guard let match = regex.firstMatch(in: text, options: [], range: NSRange(text.startIndex..., in: text)),
            match.numberOfRanges > 1, let range = Range(match.range(at: 1), in: text)
        else { return nil }
        return String(text[range])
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
/// event type > merchant rules > icon hint > fallback by sign.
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
    private let hintPattern: CompiledPattern?
    private let hintCategories: [String: String]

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
        hintPattern = spec.iconHints.flatMap { CompiledPattern($0.pattern) }
        hintCategories = spec.iconHints?.categories ?? [:]
    }

    /// Returns the category of a movement.
    /// - Parameter hint: the icon hint (see `iconHint(from:)`), used just before the fallback.
    public func categorize(title: String?, eventType: String?, amount: Double?, hint: String? = nil) -> String {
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
        if let hint, let category = hintCategories[hint.lowercased()] {
            return category
        }

        if let amount, amount > 0 {
            return fallback.positive
        }
        return fallback.negative
    }

    /// The category hint in a timeline icon (`logos/merchant-fallback-groceries/v2` → `groceries`).
    public func iconHint(from icon: String?) -> String? {
        guard let icon, let hintPattern else { return nil }
        return hintPattern.firstGroup(in: icon)?.lowercased()
    }

    /// The first default merchant rule that matches `text`.
    public func merchantCategory(for text: String) -> String? {
        merchantMatchers.first { $0.0.matches(text) }?.1
    }
}

/// Port of `finanzas/categories.py::normalize_merchant`.
///
/// The title's whitespace is collapsed, then every step replaces its matches
/// (case-insensitive) with literal text. A result without lower-case letters is
/// title-cased; an empty result falls back to the tidied title.
public struct MerchantNormalizer: Sendable {
    private let steps: [(CompiledPattern, String)]
    private let titleCase: Bool

    public init(spec: CategorySpec = .bundled) {
        steps = spec.merchantNormalization.steps.compactMap { step in
            CompiledPattern(step.pattern).map { ($0, NSRegularExpression.escapedTemplate(for: step.replacement)) }
        }
        titleCase = spec.merchantNormalization.titleCaseIfNoLowercase
    }

    public func normalize(_ title: String?) -> String {
        let original = (title ?? "").split(whereSeparator: \.isWhitespace).joined(separator: " ")
        var text = original
        for (pattern, template) in steps {
            text = pattern.replacing(in: text, with: template)
        }
        if text.isEmpty { return original }
        if titleCase, text == text.uppercased() {
            text = MerchantNormalizer.capitalizeWords(text.lowercased())
        }
        return text
    }

    /// Upper-cases the first character of the text and every character after whitespace.
    static func capitalizeWords(_ text: String) -> String {
        var out = ""
        var atWordStart = true
        for character in text {
            if character.isWhitespace {
                out.append(character)
                atWordStart = true
            } else {
                out += atWordStart ? String(character).uppercased() : String(character)
                atWordStart = false
            }
        }
        return out
    }
}
