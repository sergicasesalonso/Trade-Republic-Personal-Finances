import Foundation

/// How a category counts in the totals (mirrors the `kinds` of `categories.json`).
public enum CategoryKind: String, Sendable, Hashable, CaseIterable, Codable {
    /// Counts as spending (and towards the daily budget).
    case expense = "gasto"
    /// Counts as income.
    case income = "ingreso"
    /// Buying or selling securities, savings plans...
    case investment = "inversion"
    /// Does not count at all (e.g. transfers between your own accounts).
    case excluded = "excluido"

    /// Unknown kinds count as spending, like the desktop app does.
    public init(lenient raw: String?) {
        self = raw.flatMap(CategoryKind.init(rawValue:)) ?? .expense
    }

    /// Spanish label for the UI.
    public var label: String {
        switch self {
        case .expense: "Gasto"
        case .income: "Ingreso"
        case .investment: "Inversión"
        case .excluded: "Excluido"
        }
    }
}

/// Categories and classification rules shared with the desktop app
/// (`shared/categories.json`). Decoding is tolerant: unknown keys are ignored
/// and every key is optional, so the file can grow without breaking old builds.
public struct CategorySpec: Sendable, Hashable {
    public struct Category: Sendable, Hashable {
        public var name: String
        public var kind: CategoryKind
        public var fixed: Bool
        public var baseline: Bool

        public init(name: String, kind: CategoryKind, fixed: Bool = false, baseline: Bool = false) {
            self.name = name
            self.kind = kind
            self.fixed = fixed
            self.baseline = baseline
        }
    }

    public struct Rule: Sendable, Hashable {
        public var pattern: String
        public var category: String

        public init(pattern: String, category: String) {
            self.pattern = pattern
            self.category = category
        }
    }

    public struct Fallback: Sendable, Hashable {
        public var positive: String
        public var negative: String

        public init(positive: String, negative: String) {
            self.positive = positive
            self.negative = negative
        }
    }

    public struct ImportFilter: Sendable, Hashable {
        public var skipEventTypes: Set<String>
        public var skipStatuses: Set<String>

        public init(skipEventTypes: Set<String> = [], skipStatuses: Set<String> = []) {
            self.skipEventTypes = skipEventTypes
            self.skipStatuses = skipStatuses
        }
    }

    /// One `regex → literal replacement` step of merchant normalization.
    public struct NormalizationStep: Sendable, Hashable {
        public var pattern: String
        public var replacement: String

        public init(pattern: String, replacement: String) {
            self.pattern = pattern
            self.replacement = replacement
        }
    }

    /// `merchantNormalization`: ordered steps, then title case for all-caps names.
    public struct MerchantNormalization: Sendable, Hashable {
        public var steps: [NormalizationStep]
        public var titleCaseIfNoLowercase: Bool

        public init(steps: [NormalizationStep] = [], titleCaseIfNoLowercase: Bool = false) {
            self.steps = steps
            self.titleCaseIfNoLowercase = titleCaseIfNoLowercase
        }
    }

    /// `iconHints`: a category hint read from the timeline item's `icon`
    /// (`logos/merchant-fallback-groceries/v2` → `groceries`).
    public struct IconHints: Sendable, Hashable {
        /// Regex whose capture group 1 is the hint (case-insensitive).
        public var pattern: String
        /// Hint (lower case) → category.
        public var categories: [String: String]

        public init(pattern: String, categories: [String: String]) {
            self.pattern = pattern
            self.categories = categories
        }
    }

    public var version: Int
    public var kinds: [String]
    public var categories: [Category]
    public var merchantRules: [Rule]
    public var eventTypes: [String: String]
    public var textFirstEventTypes: Set<String>
    public var fallback: Fallback
    public var importFilter: ImportFilter
    /// How a raw title becomes a merchant name. Without steps only whitespace is tidied.
    public var merchantNormalization: MerchantNormalization
    /// Category hints from icons; `nil` when the file has none.
    public var iconHints: IconHints?

    public init(
        version: Int = 1,
        kinds: [String] = CategoryKind.allCases.map(\.rawValue),
        categories: [Category] = [],
        merchantRules: [Rule] = [],
        eventTypes: [String: String] = [:],
        textFirstEventTypes: Set<String> = [],
        fallback: Fallback = Fallback(positive: "Nómina e ingresos", negative: "Otros gastos"),
        importFilter: ImportFilter = ImportFilter(),
        merchantNormalization: MerchantNormalization = MerchantNormalization(),
        iconHints: IconHints? = nil
    ) {
        self.version = version
        self.kinds = kinds
        self.categories = categories
        self.merchantRules = merchantRules
        self.eventTypes = eventTypes
        self.textFirstEventTypes = textFirstEventTypes
        self.fallback = fallback
        self.importFilter = importFilter
        self.merchantNormalization = merchantNormalization
        self.iconHints = iconHints
    }
}

// MARK: - Loading

extension CategorySpec {
    public enum LoadError: Error, Equatable {
        case missingResource
    }

    /// Decodes a spec from the JSON data of a `categories.json` file.
    public static func decode(from data: Data) throws -> CategorySpec {
        try JSONDecoder().decode(CategorySpec.self, from: data)
    }

    /// Loads the copy of `shared/categories.json` bundled with FinanceCore.
    public static func loadBundled() throws -> CategorySpec {
        guard let url = Bundle.module.url(forResource: "categories", withExtension: "json") else {
            throw LoadError.missingResource
        }
        return try decode(from: Data(contentsOf: url))
    }

    /// The bundled spec. The file ships with the package, so failing to read it is a build error.
    public static let bundled: CategorySpec = {
        do {
            return try loadBundled()
        } catch {
            preconditionFailure("categories.json is missing or invalid: \(error)")
        }
    }()
}

// MARK: - Tolerant decoding

extension CategorySpec: Decodable {
    private enum CodingKeys: String, CodingKey {
        case version, kinds, categories, merchantRules, eventTypes, textFirstEventTypes, fallback
        case importFilter = "import"
        case merchantNormalization, iconHints
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let defaults = CategorySpec()
        version = (try? container.decodeIfPresent(Int.self, forKey: .version)) ?? defaults.version
        kinds = (try? container.decodeIfPresent([String].self, forKey: .kinds)) ?? defaults.kinds
        categories = try container.decodeIfPresent([Category].self, forKey: .categories) ?? []
        merchantRules = try container.decodeIfPresent([Rule].self, forKey: .merchantRules) ?? []
        eventTypes = try container.decodeIfPresent([String: String].self, forKey: .eventTypes) ?? [:]
        textFirstEventTypes = Set(try container.decodeIfPresent([String].self, forKey: .textFirstEventTypes) ?? [])
        fallback = (try? container.decodeIfPresent(Fallback.self, forKey: .fallback)) ?? defaults.fallback
        importFilter = (try? container.decodeIfPresent(ImportFilter.self, forKey: .importFilter)) ?? defaults.importFilter
        merchantNormalization =
            (try? container.decodeIfPresent(MerchantNormalization.self, forKey: .merchantNormalization))
            ?? MerchantNormalization()
        iconHints = try? container.decodeIfPresent(IconHints.self, forKey: .iconHints)
    }
}

extension CategorySpec.Category: Decodable {
    private enum CodingKeys: String, CodingKey { case name, kind, fixed, baseline }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        kind = CategoryKind(lenient: try? container.decodeIfPresent(String.self, forKey: .kind))
        fixed = (try? container.decodeIfPresent(Bool.self, forKey: .fixed)) ?? false
        baseline = (try? container.decodeIfPresent(Bool.self, forKey: .baseline)) ?? false
    }
}

extension CategorySpec.Rule: Decodable {
    private enum CodingKeys: String, CodingKey { case pattern, category }
}

extension CategorySpec.Fallback: Decodable {
    private enum CodingKeys: String, CodingKey { case positive, negative }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let defaults = CategorySpec().fallback
        positive = (try? container.decodeIfPresent(String.self, forKey: .positive)) ?? defaults.positive
        negative = (try? container.decodeIfPresent(String.self, forKey: .negative)) ?? defaults.negative
    }
}

extension CategorySpec.ImportFilter: Decodable {
    private enum CodingKeys: String, CodingKey { case skipEventTypes, skipStatuses }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        skipEventTypes = Set((try? container.decodeIfPresent([String].self, forKey: .skipEventTypes)) ?? [])
        skipStatuses = Set((try? container.decodeIfPresent([String].self, forKey: .skipStatuses)) ?? [])
    }
}

extension CategorySpec.NormalizationStep: Decodable {
    private enum CodingKeys: String, CodingKey { case pattern, replacement }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        pattern = try container.decode(String.self, forKey: .pattern)
        replacement = (try? container.decodeIfPresent(String.self, forKey: .replacement)) ?? ""
    }
}

extension CategorySpec.MerchantNormalization: Decodable {
    private enum CodingKeys: String, CodingKey { case steps, titleCaseIfNoLowercase }

    /// `{"steps": [...], "titleCaseIfNoLowercase": true}`; a bare list of steps is also accepted.
    public init(from decoder: any Decoder) throws {
        if let steps = try? decoder.singleValueContainer().decode([CategorySpec.NormalizationStep].self) {
            self.init(steps: steps)
            return
        }
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            steps: (try? container.decodeIfPresent([CategorySpec.NormalizationStep].self, forKey: .steps)) ?? [],
            titleCaseIfNoLowercase: (try? container.decodeIfPresent(Bool.self, forKey: .titleCaseIfNoLowercase)) ?? false)
    }
}

extension CategorySpec.IconHints: Decodable {
    private enum CodingKeys: String, CodingKey { case pattern, categories }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        pattern = try container.decode(String.self, forKey: .pattern)
        let raw = (try? container.decodeIfPresent([String: String].self, forKey: .categories)) ?? [:]
        categories = Dictionary(raw.map { ($0.key.lowercased(), $0.value) }, uniquingKeysWith: { first, _ in first })
    }
}

// MARK: - Category table

/// Kind and fixed flag of each category, as the budget engine needs them.
public struct CategoryInfo: Sendable, Hashable, Identifiable {
    public var name: String
    public var kind: CategoryKind
    public var fixed: Bool
    public var baseline: Bool

    public var id: String { name }

    public init(name: String, kind: CategoryKind, fixed: Bool = false, baseline: Bool = false) {
        self.name = name
        self.kind = kind
        self.fixed = fixed
        self.baseline = baseline
    }
}

/// Lookup of categories by name. Unknown names count as non-fixed spending.
public struct CategoryTable: Sendable, Hashable {
    public private(set) var byName: [String: CategoryInfo]

    public init(_ categories: [CategoryInfo]) {
        byName = Dictionary(categories.map { ($0.name, $0) }, uniquingKeysWith: { _, last in last })
    }

    public init(spec: CategorySpec) {
        self.init(spec.categories.map { CategoryInfo(name: $0.name, kind: $0.kind, fixed: $0.fixed, baseline: $0.baseline) })
    }

    public func kind(of name: String) -> CategoryKind { byName[name]?.kind ?? .expense }
    public func isFixed(_ name: String) -> Bool { byName[name]?.fixed ?? false }
    /// Recurring income (salary, interest...) used for the expected income.
    public func isBaseline(_ name: String) -> Bool { byName[name]?.baseline ?? false }

    public mutating func upsert(_ info: CategoryInfo) { byName[info.name] = info }
}
