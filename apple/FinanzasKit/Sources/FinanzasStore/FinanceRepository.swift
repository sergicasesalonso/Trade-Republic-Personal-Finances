import CryptoKit
import FinanceCore
import Foundation
import SwiftData

/// Errors of repository operations, with Spanish messages for the UI.
public enum RepositoryError: Error, Sendable, Equatable, LocalizedError {
    case sameCategory
    case categoryNotFound(String)

    public var errorDescription: String? {
        switch self {
        case .sameCategory: "La categoría de destino tiene que ser otra."
        case .categoryNotFound(let name): "No existe la categoría «\(name)»."
        }
    }
}

/// New and updated movements of an upsert.
public struct UpsertResult: Sendable, Hashable {
    public var new: Int
    public var updated: Int

    public init(new: Int, updated: Int) {
        self.new = new
        self.updated = updated
    }
}

/// A user rule as the UI lists it.
public struct RuleInfo: Sendable, Hashable, Identifiable {
    public var id: UUID
    public var position: Int
    public var pattern: String
    public var category: String
}

/// A stored monthly target. `month` is `nil` for the generic target (`*`).
public struct BudgetInfo: Sendable, Hashable {
    public var month: YearMonth?
    public var category: String
    public var amount: Double
}

/// Portfolio value of one day.
public struct SnapshotInfo: Sendable, Hashable, Identifiable {
    public var day: CalendarDay
    public var takenAt: Date
    public var cash: Double?
    public var invested: Double

    public var id: CalendarDay { day }
    public var total: Double { (cash ?? 0) + invested }
}

/// One synchronization attempt.
public struct SyncLogEntry: Sendable, Hashable {
    public var startedAt: Date
    public var finishedAt: Date
    public var outcome: String
    public var newCount: Int
    public var updatedCount: Int
    public var message: String?
}

/// All reads and writes of the app's data, a port of `finanzas/db.py`.
///
/// It runs on its own serial executor (`@ModelActor`) and only hands out
/// `FinanceCore` value types, so callers never touch `@Model` objects across
/// threads. Default categories are inserted on first use, and movements are
/// recategorized when the shared rules change.
@ModelActor
public actor FinanceRepository {
    private var spec: CategorySpec = .bundled
    private var seeded = false

    /// Uses another categories spec (tests, or a newer downloaded file).
    public func setCategorySpec(_ spec: CategorySpec) {
        self.spec = spec
        seeded = false
    }

    // MARK: - Movements

    /// Inserts or updates movements, categorizing them with the current rules and
    /// their icon hint. Manual categories are kept. Unknown categories are created
    /// as spending. Movements that arrive unchanged are not counted.
    @discardableResult
    public func upsert(transactions: [ImportedTransaction]) throws -> UpsertResult {
        try ensureSeeded()
        let categorize = try makeCategorize()
        let normalizer = MerchantNormalizer(spec: spec)
        var existing = Dictionary(try fetchAll(TransactionRecord.self).map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        var knownCategories = Set(try fetchAll(CategoryRecord.self).map(\.name))
        var result = UpsertResult(new: 0, updated: 0)

        for tx in transactions {
            let merchant = normalizer.normalize(tx.title)
            let category: String
            if let record = existing[tx.id] {
                let hint = tx.categoryHint ?? record.categoryHint
                category =
                    record.categoryManual
                    ? record.category : categorize(tx.title, tx.eventType, tx.amount, hint)
                let unchanged =
                    record.timestamp == tx.timestamp && record.date == tx.date.iso && record.title == tx.title
                    && record.subtitle == tx.subtitle && record.eventType == tx.eventType && record.amount == tx.amount
                    && record.currency == tx.currency && record.category == category && record.merchant == merchant
                    && (tx.categoryHint == nil || record.categoryHint == tx.categoryHint)
                if unchanged { continue }
                record.timestamp = tx.timestamp
                record.date = tx.date.iso
                record.title = tx.title
                record.subtitle = tx.subtitle
                record.eventType = tx.eventType
                record.amount = tx.amount
                record.currency = tx.currency
                record.category = category
                record.merchant = merchant
                record.categoryHint = hint
                result.updated += 1
            } else {
                category = categorize(tx.title, tx.eventType, tx.amount, tx.categoryHint)
                let record = TransactionRecord(
                    id: tx.id, timestamp: tx.timestamp, date: tx.date.iso, title: tx.title, subtitle: tx.subtitle,
                    eventType: tx.eventType, amount: tx.amount, currency: tx.currency, category: category,
                    merchant: merchant, categoryHint: tx.categoryHint)
                modelContext.insert(record)
                existing[tx.id] = record
                result.new += 1
            }
            if knownCategories.insert(category).inserted {
                modelContext.insert(CategoryRecord(name: category, kind: .expense))
            }
        }
        try modelContext.save()
        return result
    }

    /// Applies the rules again to every movement not edited by hand. Returns how many were checked.
    @discardableResult
    public func recategorizeAll() throws -> Int {
        try ensureSeeded()
        return try recategorize()
    }

    private func recategorize() throws -> Int {
        let categorize = try makeCategorize()
        var knownCategories = Set(try fetchAll(CategoryRecord.self).map(\.name))
        let records = try fetchAll(TransactionRecord.self).filter { !$0.categoryManual }
        for record in records {
            record.category = categorize(record.title, record.eventType, record.amount, record.categoryHint)
            if knownCategories.insert(record.category).inserted {
                modelContext.insert(CategoryRecord(name: record.category, kind: .expense))
            }
        }
        try modelContext.save()
        return records.count
    }

    /// Sets a movement's category by hand; rules will no longer change it.
    public func setCategory(transactionID: String, category: String) throws {
        guard let record = try transactionRecord(transactionID) else { return }
        record.category = category
        record.categoryManual = true
        try modelContext.save()
    }

    /// Gives a movement back to the rules.
    public func resetCategory(transactionID: String) throws {
        guard let record = try transactionRecord(transactionID) else { return }
        record.categoryManual = false
        record.category = try makeCategorize()(record.title, record.eventType, record.amount, record.categoryHint)
        try modelContext.save()
    }

    /// Movements, newest first, optionally of one month.
    public func transactions(in month: YearMonth? = nil) throws -> [Transaction] {
        let descriptor = FetchDescriptor<TransactionRecord>(sortBy: [SortDescriptor(\.timestamp, order: .reverse)])
        let prefix = month.map { $0.iso + "-" }
        return try modelContext.fetch(descriptor)
            .filter { prefix == nil || $0.date.hasPrefix(prefix!) }
            .map(FinanceRepository.transaction(from:))
    }

    /// Ids of every stored movement (to stop the timeline download early).
    public func knownTransactionIDs() throws -> Set<String> {
        Set(try fetchAll(TransactionRecord.self).map(\.id))
    }

    static func transaction(from record: TransactionRecord) -> Transaction {
        Transaction(
            id: record.id, timestamp: record.timestamp,
            date: CalendarDay(iso: record.date) ?? CalendarDay(date: record.timestamp), title: record.title,
            subtitle: record.subtitle, eventType: record.eventType, amount: record.amount, currency: record.currency,
            category: record.category, categoryManual: record.categoryManual, merchant: record.merchant,
            categoryHint: record.categoryHint)
    }

    // MARK: - Categories

    /// Categories sorted by kind and name.
    public func categories() throws -> [CategoryInfo] {
        try ensureSeeded()
        let order = Dictionary(uniqueKeysWithValues: CategoryKind.allCases.enumerated().map { ($1, $0) })
        return try fetchAll(CategoryRecord.self)
            .map { CategoryInfo(name: $0.name, kind: $0.kind, fixed: $0.fixed, baseline: $0.baseline) }
            .sorted { (order[$0.kind] ?? 0, $0.name) < (order[$1.kind] ?? 0, $1.name) }
    }

    public func categoryTable() throws -> CategoryTable {
        CategoryTable(try categories())
    }

    /// Creates or updates a category.
    public func saveCategory(name: String, kind: CategoryKind, fixed: Bool = false) throws {
        try ensureSeeded()
        if let record = try fetchAll(CategoryRecord.self).first(where: { $0.name == name }) {
            record.kind = kind
            record.fixed = fixed
        } else {
            modelContext.insert(CategoryRecord(name: name, kind: kind, fixed: fixed))
        }
        try modelContext.save()
    }

    /// Deletes a category and moves its movements, rules and budgets to `target`
    /// (a month's budget is dropped when `target` already has one). The category is
    /// remembered as deleted, so neither the default rules nor the next sync bring
    /// it back. Returns how many movements moved.
    @discardableResult
    public func deleteCategory(_ name: String, reassignTo target: String) throws -> Int {
        guard name != target else { throw RepositoryError.sameCategory }
        try ensureSeeded()
        let categories = try fetchAll(CategoryRecord.self)
        guard categories.contains(where: { $0.name == name }) else { throw RepositoryError.categoryNotFound(name) }
        guard categories.contains(where: { $0.name == target }) else { throw RepositoryError.categoryNotFound(target) }

        let moved = try fetchAll(TransactionRecord.self).filter { $0.category == name }
        for record in moved { record.category = target }
        for rule in try fetchAll(RuleRecord.self) where rule.category == name {
            rule.category = target
        }
        let budgets = try fetchAll(BudgetRecord.self)
        let targetKeys = Set(budgets.filter { $0.category == target }.map(\.month))
        for budget in budgets where budget.category == name {
            if targetKeys.contains(budget.month) {
                modelContext.delete(budget)
            } else {
                budget.category = target
                budget.key = BudgetRecord.key(month: budget.month, category: target)
            }
        }
        for record in categories where record.name == name {
            modelContext.delete(record)
        }

        var deleted = try deletedCategories().mapValues { $0 == name ? target : $0 }
        deleted[name] = target
        deleted[target] = nil
        try setSetting(FinanceRepository.deletedCategoriesKey, json: deleted)
        try modelContext.save()
        return moved.count
    }

    /// Deleted categories and where their movements go now.
    public func deletedCategories() throws -> [String: String] {
        guard let text = try setting(FinanceRepository.deletedCategoriesKey) else { return [:] }
        return (try? JSONDecoder().decode([String: String].self, from: Data(text.utf8))) ?? [:]
    }

    // MARK: - Rules

    /// User rules in the order they apply.
    public func rules() throws -> [RuleInfo] {
        try fetchAll(RuleRecord.self)
            .sorted { $0.position < $1.position }
            .map { RuleInfo(id: $0.ruleID, position: $0.position, pattern: $0.pattern, category: $0.category) }
    }

    /// Adds a rule after the existing ones. Call `recategorizeAll()` to apply it.
    @discardableResult
    public func addRule(pattern: String, category: String) throws -> UUID {
        let position = (try fetchAll(RuleRecord.self).map(\.position).max() ?? 0) + 1
        let record = RuleRecord(position: position, pattern: pattern, category: category)
        modelContext.insert(record)
        try modelContext.save()
        return record.ruleID
    }

    public func deleteRule(id: UUID) throws {
        for record in try fetchAll(RuleRecord.self) where record.ruleID == id {
            modelContext.delete(record)
        }
        try modelContext.save()
    }

    // MARK: - Budgets

    /// Sets a target. `month` `nil` means every month (`*`); `category` can be a
    /// category, `BudgetKey.total` or `BudgetKey.savings`. `nil` or ≤ 0 deletes it.
    public func setBudget(_ amount: Double?, category: String, month: YearMonth? = nil) throws {
        let monthKey = month?.iso ?? "*"
        let key = BudgetRecord.key(month: monthKey, category: category)
        let existing = try fetchAll(BudgetRecord.self).first { $0.key == key }
        if let amount, amount > 0 {
            if let existing {
                existing.amount = amount
            } else {
                modelContext.insert(BudgetRecord(month: monthKey, category: category, amount: amount))
            }
        } else if let existing {
            modelContext.delete(existing)
        }
        try modelContext.save()
    }

    /// Effective targets of a month: the generic ones (`*`) overridden by the month's own.
    public func budgets(for month: YearMonth) throws -> [String: Double] {
        var result: [String: Double] = [:]
        let all = try fetchAll(BudgetRecord.self)
        for scope in ["*", month.iso] {
            for record in all where record.month == scope {
                result[record.category] = record.amount
            }
        }
        return result
    }

    /// Every stored target.
    public func allBudgets() throws -> [BudgetInfo] {
        try fetchAll(BudgetRecord.self)
            .map { BudgetInfo(month: YearMonth(iso: $0.month), category: $0.category, amount: $0.amount) }
            .sorted { ($0.month?.iso ?? "*", $0.category) < ($1.month?.iso ?? "*", $1.category) }
    }

    // MARK: - Engine helpers

    /// A budget engine over every movement.
    public func budgetEngine() throws -> BudgetEngine {
        BudgetEngine(transactions: try transactions(), categories: try categoryTable())
    }

    /// The daily plan of `month` with its effective targets.
    public func dailyPlan(month: YearMonth, today: CalendarDay) throws -> DailyPlan {
        try budgetEngine().dailyPlan(budgets: try budgets(for: month), month: month, today: today)
    }

    // MARK: - Portfolio

    /// Replaces the positions and stores the day's snapshot (one per day; the last wins).
    public func savePortfolio(_ snapshot: PortfolioSnapshot, timeZone: TimeZone = .current) throws {
        for record in try fetchAll(PositionRecord.self) {
            modelContext.delete(record)
        }
        for position in snapshot.positions {
            modelContext.insert(
                PositionRecord(
                    isin: position.isin, name: position.name, quantity: position.quantity, price: position.price,
                    averageCost: position.averageCost, netValue: position.value))
        }
        let day = CalendarDay(date: snapshot.takenAt, timeZone: timeZone).iso
        if let record = try fetchAll(SnapshotRecord.self).first(where: { $0.day == day }) {
            record.takenAt = snapshot.takenAt
            record.cash = snapshot.cash
            record.invested = snapshot.invested
        } else {
            modelContext.insert(
                SnapshotRecord(day: day, takenAt: snapshot.takenAt, cash: snapshot.cash, invested: snapshot.invested))
        }
        try modelContext.save()
    }

    /// Latest positions, largest value first.
    public func positions() throws -> [Position] {
        try fetchAll(PositionRecord.self)
            .map {
                Position(
                    isin: $0.isin, name: $0.name, quantity: $0.quantity, averageCost: $0.averageCost, price: $0.price,
                    value: $0.netValue)
            }
            .sorted { ($0.value ?? 0) > ($1.value ?? 0) }
    }

    /// Daily snapshots, oldest first.
    public func snapshots() throws -> [SnapshotInfo] {
        try fetchAll(SnapshotRecord.self)
            .compactMap { record in
                CalendarDay(iso: record.day).map {
                    SnapshotInfo(day: $0, takenAt: record.takenAt, cash: record.cash, invested: record.invested)
                }
            }
            .sorted { $0.day < $1.day }
    }

    // MARK: - Sync log

    public func logSync(
        startedAt: Date, finishedAt: Date, outcome: String, newCount: Int = 0, updatedCount: Int = 0,
        message: String? = nil
    ) throws {
        modelContext.insert(
            SyncLogRecord(
                startedAt: startedAt, finishedAt: finishedAt, outcome: outcome, newCount: newCount,
                updatedCount: updatedCount, message: message))
        try modelContext.save()
    }

    /// Sync attempts, newest first.
    public func syncLog(limit: Int = 50) throws -> [SyncLogEntry] {
        var descriptor = FetchDescriptor<SyncLogRecord>(sortBy: [SortDescriptor(\.startedAt, order: .reverse)])
        descriptor.fetchLimit = limit
        return try modelContext.fetch(descriptor).map {
            SyncLogEntry(
                startedAt: $0.startedAt, finishedAt: $0.finishedAt, outcome: $0.outcome, newCount: $0.newCount,
                updatedCount: $0.updatedCount, message: $0.message)
        }
    }

    // MARK: - Private

    private func fetchAll<T: PersistentModel>(_ type: T.Type) throws -> [T] {
        try modelContext.fetch(FetchDescriptor<T>())
    }

    private func transactionRecord(_ id: String) throws -> TransactionRecord? {
        var descriptor = FetchDescriptor<TransactionRecord>(predicate: #Predicate { $0.id == id })
        descriptor.fetchLimit = 1
        return try modelContext.fetch(descriptor).first
    }

    // MARK: - Categorization and settings

    static let deletedCategoriesKey = "deletedCategories"
    static let rulesFingerprintKey = "rulesFingerprint"

    /// `categorize` with the user rules and the icon hint, never returning a deleted category.
    private func makeCategorize() throws -> (String, String, Double, String?) -> String {
        let rules = try fetchAll(RuleRecord.self)
            .sorted { $0.position < $1.position }
            .map { UserRule(pattern: $0.pattern, category: $0.category) }
        let categorizer = Categorizer(spec: spec, userRules: rules)
        let deleted = try deletedCategories()
        return { title, eventType, amount, hint in
            var category = categorizer.categorize(title: title, eventType: eventType, amount: amount, hint: hint)
            var seen: Set<String> = []
            while let next = deleted[category], seen.insert(category).inserted {
                category = next
            }
            return category
        }
    }

    private func setting(_ key: String) throws -> String? {
        try fetchAll(SettingRecord.self).first { $0.key == key }?.value
    }

    private func setSetting(_ key: String, value: String?) throws {
        let existing = try fetchAll(SettingRecord.self).first { $0.key == key }
        switch (existing, value) {
        case (let record?, let value?): record.value = value
        case (let record?, nil): modelContext.delete(record)
        case (nil, let value?): modelContext.insert(SettingRecord(key: key, value: value))
        case (nil, nil): break
        }
    }

    private func setSetting(_ key: String, json: [String: String]) throws {
        let data = try JSONEncoder().encode(json)
        try setSetting(key, value: json.isEmpty ? nil : String(decoding: data, as: UTF8.self))
    }

    /// Identifies the shared classification rules, to recategorize when they change.
    static func rulesFingerprint(_ spec: CategorySpec) -> String {
        var parts = spec.merchantRules.map { "r\t\($0.pattern)\t\($0.category)" }
        parts += spec.eventTypes.sorted { $0.key < $1.key }.map { "e\t\($0.key)\t\($0.value)" }
        parts += spec.textFirstEventTypes.sorted().map { "t\t\($0)" }
        parts.append("f\t\(spec.fallback.positive)\t\(spec.fallback.negative)")
        if let hints = spec.iconHints {
            parts.append("h\t\(hints.pattern)")
            parts += hints.categories.sorted { $0.key < $1.key }.map { "c\t\($0.key)\t\($0.value)" }
        }
        let digest = SHA256.hash(data: Data(parts.joined(separator: "\n").utf8))
        return digest.map { String(format: "%02x", $0) }.joined()
    }

    /// Inserts the spec's categories that are missing and not deleted (like
    /// `INSERT OR IGNORE`), and recategorizes when the shared rules changed.
    private func ensureSeeded() throws {
        guard !seeded else { return }
        let existing = Set(try fetchAll(CategoryRecord.self).map(\.name))
        let deleted = try deletedCategories()
        for category in spec.categories where !existing.contains(category.name) && deleted[category.name] == nil {
            modelContext.insert(
                CategoryRecord(name: category.name, kind: category.kind, fixed: category.fixed, baseline: category.baseline))
        }
        let fingerprint = FinanceRepository.rulesFingerprint(spec)
        if try setting(FinanceRepository.rulesFingerprintKey) != fingerprint {
            _ = try recategorize()
            try setSetting(FinanceRepository.rulesFingerprintKey, value: fingerprint)
        }
        try modelContext.save()
        seeded = true
    }
}
