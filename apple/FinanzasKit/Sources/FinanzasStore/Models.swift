import FinanceCore
import Foundation
import SwiftData

/// A money movement (`transactions` table of the desktop app).
@Model
public final class TransactionRecord {
    @Attribute(.unique) public var id: String
    public var timestamp: Date
    /// Local date, `yyyy-MM-dd`.
    public var date: String
    public var title: String
    public var subtitle: String
    public var eventType: String
    public var amount: Double
    public var currency: String
    public var category: String
    /// The user chose the category; rules no longer change it.
    public var categoryManual: Bool
    public var merchant: String
    /// Category hint from the timeline icon (`groceries`...), kept for recategorization.
    public var categoryHint: String?
    public var note: String?

    public init(
        id: String, timestamp: Date, date: String, title: String, subtitle: String, eventType: String,
        amount: Double, currency: String, category: String, categoryManual: Bool = false, merchant: String,
        categoryHint: String? = nil, note: String? = nil
    ) {
        self.id = id
        self.timestamp = timestamp
        self.date = date
        self.title = title
        self.subtitle = subtitle
        self.eventType = eventType
        self.amount = amount
        self.currency = currency
        self.category = category
        self.categoryManual = categoryManual
        self.merchant = merchant
        self.categoryHint = categoryHint
        self.note = note
    }
}

/// A small key/value setting (JSON text), e.g. deleted categories or the rules fingerprint.
@Model
public final class SettingRecord {
    @Attribute(.unique) public var key: String
    public var value: String

    public init(key: String, value: String) {
        self.key = key
        self.value = value
    }
}

/// A category and how it counts.
@Model
public final class CategoryRecord {
    @Attribute(.unique) public var name: String
    /// Raw `CategoryKind` (`gasto`, `ingreso`, `inversion`, `excluido`).
    public var kindRaw: String
    /// Fixed cost (rent, bills...): reserved at the start of the month.
    public var fixed: Bool
    /// Regular income used as a baseline.
    public var baseline: Bool

    public var kind: CategoryKind {
        get { CategoryKind(lenient: kindRaw) }
        set { kindRaw = newValue.rawValue }
    }

    public init(name: String, kind: CategoryKind, fixed: Bool = false, baseline: Bool = false) {
        self.name = name
        self.kindRaw = kind.rawValue
        self.fixed = fixed
        self.baseline = baseline
    }
}

/// A user classification rule. Rules apply in `position` order.
@Model
public final class RuleRecord {
    @Attribute(.unique) public var ruleID: UUID
    public var position: Int
    public var pattern: String
    public var category: String

    public init(ruleID: UUID = UUID(), position: Int, pattern: String, category: String) {
        self.ruleID = ruleID
        self.position = position
        self.pattern = pattern
        self.category = category
    }
}

/// A monthly target. `month` is `yyyy-MM` or `*` (every month without its own);
/// `category` is a category name, `__TOTAL__` or `__AHORRO__`.
@Model
public final class BudgetRecord {
    /// `month|category`, unique.
    @Attribute(.unique) public var key: String
    public var month: String
    public var category: String
    public var amount: Double

    public init(month: String, category: String, amount: Double) {
        self.key = BudgetRecord.key(month: month, category: category)
        self.month = month
        self.category = category
        self.amount = amount
    }

    static func key(month: String, category: String) -> String { "\(month)|\(category)" }
}

/// Portfolio value of one day (the last sync of the day wins).
@Model
public final class SnapshotRecord {
    /// `yyyy-MM-dd`.
    @Attribute(.unique) public var day: String
    public var takenAt: Date
    public var cash: Double?
    public var invested: Double

    public init(day: String, takenAt: Date, cash: Double?, invested: Double) {
        self.day = day
        self.takenAt = takenAt
        self.cash = cash
        self.invested = invested
    }
}

/// A holding of the latest portfolio.
@Model
public final class PositionRecord {
    @Attribute(.unique) public var isin: String
    public var name: String
    public var quantity: Double
    public var price: Double?
    public var averageCost: Double?
    public var netValue: Double?

    public init(isin: String, name: String, quantity: Double, price: Double?, averageCost: Double?, netValue: Double?) {
        self.isin = isin
        self.name = name
        self.quantity = quantity
        self.price = price
        self.averageCost = averageCost
        self.netValue = netValue
    }
}

/// One synchronization attempt.
@Model
public final class SyncLogRecord {
    public var startedAt: Date
    public var finishedAt: Date
    /// `ok`, `loginRequired` or `failed`.
    public var outcome: String
    public var newCount: Int
    public var updatedCount: Int
    public var message: String?

    public init(startedAt: Date, finishedAt: Date, outcome: String, newCount: Int, updatedCount: Int, message: String?) {
        self.startedAt = startedAt
        self.finishedAt = finishedAt
        self.outcome = outcome
        self.newCount = newCount
        self.updatedCount = updatedCount
        self.message = message
    }
}

/// The SwiftData schema of the app and container factories.
public enum FinanzasSchema {
    public static var models: [any PersistentModel.Type] {
        [
            TransactionRecord.self, CategoryRecord.self, RuleRecord.self, BudgetRecord.self,
            SnapshotRecord.self, PositionRecord.self, SyncLogRecord.self, SettingRecord.self,
        ]
    }

    /// A container on disk (default location, or `url`), without CloudKit.
    public static func makeContainer(url: URL? = nil) throws -> ModelContainer {
        let schema = Schema(models)
        let configuration =
            if let url {
                ModelConfiguration(schema: schema, url: url, cloudKitDatabase: .none)
            } else {
                ModelConfiguration(schema: schema, cloudKitDatabase: .none)
            }
        return try ModelContainer(for: schema, configurations: configuration)
    }

    /// A private in-memory container (tests and previews).
    public static func makeInMemoryContainer() throws -> ModelContainer {
        let schema = Schema(models)
        let configuration = ModelConfiguration(
            UUID().uuidString, schema: schema, isStoredInMemoryOnly: true, cloudKitDatabase: .none)
        return try ModelContainer(for: schema, configurations: configuration)
    }
}
