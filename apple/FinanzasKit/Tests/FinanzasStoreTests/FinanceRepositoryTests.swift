import FinanceCore
import Foundation
import SwiftData
import Testing

@testable import FinanzasStore

extension ImportedTransaction {
    /// Test factory with the fields that matter for categorization.
    static func fixture(
        _ id: String, _ date: String, _ amount: Double, title: String, eventType: String = "CARD_SUCCESSFUL_TRANSACTION",
        hint: String? = nil
    ) -> ImportedTransaction {
        ImportedTransaction(
            id: id, timestamp: ISOTimestamp.parse(date + "T12:00:00Z")!, date: CalendarDay(iso: date)!, title: title,
            eventType: eventType, amount: amount, categoryHint: hint)
    }
}

func makeRepository() throws -> FinanceRepository {
    FinanceRepository(modelContainer: try FinanzasSchema.makeInMemoryContainer())
}

@Suite("FinanceRepository", .serialized)
struct FinanceRepositoryTests {
    @Test("upsert counts new and updated and keeps manual categories")
    func upsert() async throws {
        let repo = try makeRepository()
        let first = try await repo.upsert(transactions: [
            .fixture("1", "2024-06-05", -30, title: "Mercadona"),
            .fixture("2", "2024-06-06", -12, title: "Glovo"),
        ])
        #expect(first == UpsertResult(new: 2, updated: 0))
        try await repo.setCategory(transactionID: "1", category: "Hogar")

        let second = try await repo.upsert(transactions: [
            .fixture("1", "2024-06-05", -31, title: "Mercadona"),
            .fixture("3", "2024-06-07", -5, title: "Tienda rara"),
        ])
        #expect(second == UpsertResult(new: 1, updated: 1))
        // The same data again changes nothing.
        let third = try await repo.upsert(transactions: [
            .fixture("1", "2024-06-05", -31, title: "Mercadona"),
            .fixture("3", "2024-06-07", -5, title: "Tienda rara"),
        ])
        #expect(third == UpsertResult(new: 0, updated: 0))

        let byID = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0) })
        #expect(byID["1"]?.category == "Hogar")
        #expect(byID["1"]?.categoryManual == true)
        #expect(byID["1"]?.amount == -31)
        #expect(byID["2"]?.category == "Restaurantes y bares")
        #expect(byID["3"]?.category == "Otros gastos")
        #expect(try await repo.knownTransactionIDs() == ["1", "2", "3"])
        #expect(try await repo.transactions().map(\.id) == ["3", "2", "1"])
        #expect(try await repo.transactions(in: YearMonth(iso: "2024-05")).isEmpty)
    }

    @Test("icon hints categorize, are kept and survive recategorization")
    func hints() async throws {
        let repo = try makeRepository()
        try await repo.upsert(transactions: [
            .fixture("1", "2024-06-05", -8, title: "Casa Paco", hint: "restaurants"),
            .fixture("2", "2024-06-05", -8, title: "SUMUP *CASA PACO SL", hint: "unknownhint"),
        ])
        var byID = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0) })
        #expect(byID["1"]?.category == "Restaurantes y bares")
        #expect(byID["1"]?.categoryHint == "restaurants")
        #expect(byID["2"]?.category == "Otros gastos")
        #expect(byID["2"]?.merchant == "Casa Paco")

        // An update without a hint keeps the stored one.
        let result = try await repo.upsert(transactions: [.fixture("1", "2024-06-05", -9, title: "Casa Paco")])
        #expect(result == UpsertResult(new: 0, updated: 1))
        try await repo.recategorizeAll()
        byID = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0) })
        #expect(byID["1"]?.categoryHint == "restaurants")
        #expect(byID["1"]?.category == "Restaurantes y bares")
    }

    @Test("default categories are seeded and unknown ones are created as spending")
    func categories() async throws {
        let repo = try makeRepository()
        let defaults = try await repo.categories()
        #expect(defaults.count == CategorySpec.bundled.categories.count)
        #expect(defaults.first { $0.name == "Vivienda" }?.fixed == true)
        #expect(defaults.first?.kind == .expense)

        try await repo.addRule(pattern: "gimnasio", category: "Deporte")
        try await repo.upsert(transactions: [.fixture("1", "2024-06-05", -40, title: "Gimnasio Centro")])
        let table = try await repo.categoryTable()
        #expect(table.kind(of: "Deporte") == .expense)
        #expect(try await repo.categories().count == defaults.count + 1)

        try await repo.saveCategory(name: "Deporte", kind: .expense, fixed: true)
        #expect(try await repo.categoryTable().isFixed("Deporte"))
    }

    @Test("rules: order, recategorize, delete")
    func rules() async throws {
        let repo = try makeRepository()
        try await repo.upsert(transactions: [
            .fixture("1", "2024-06-05", -30, title: "Mercadona"),
            .fixture("2", "2024-06-05", -30, title: "Bar Pepe"),
        ])
        try await repo.setCategory(transactionID: "2", category: "Ocio y suscripciones")
        let first = try await repo.addRule(pattern: "merca", category: "Compras")
        try await repo.addRule(pattern: "mercadona", category: "Hogar")
        #expect(try await repo.rules().map(\.pattern) == ["merca", "mercadona"])

        #expect(try await repo.recategorizeAll() == 1)
        var byID = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0.category) })
        #expect(byID["1"] == "Compras")
        #expect(byID["2"] == "Ocio y suscripciones")

        try await repo.deleteRule(id: first)
        try await repo.recategorizeAll()
        byID = Dictionary(uniqueKeysWithValues: try await repo.transactions().map { ($0.id, $0.category) })
        #expect(byID["1"] == "Hogar")

        try await repo.resetCategory(transactionID: "2")
        #expect(try await repo.transactions().first { $0.id == "2" }?.category == "Restaurantes y bares")
    }

    @Test("deleting a category moves movements, rules and budgets and is remembered")
    func deleteCategory() async throws {
        let repo = try makeRepository()
        let june = YearMonth(iso: "2024-06")!
        try await repo.saveCategory(name: "Comida", kind: .expense)
        try await repo.upsert(transactions: [.fixture("1", "2024-06-05", -30, title: "Mercadona")])
        try await repo.addRule(pattern: "lidl", category: "Supermercado")
        try await repo.setBudget(200, category: "Supermercado")
        try await repo.setBudget(50, category: "Supermercado", month: june)
        try await repo.setBudget(80, category: "Comida", month: june)
        #expect(try await repo.deleteCategory("Supermercado", reassignTo: "Comida") == 1)

        let tx = try #require(try await repo.transactions().first)
        #expect(tx.category == "Comida")
        #expect(!tx.categoryManual)
        #expect(try await repo.rules().map(\.category) == ["Comida"])
        #expect(try await repo.budgets(for: june) == ["Comida": 80])
        #expect(try await repo.budgets(for: YearMonth(iso: "2024-07")!) == ["Comida": 200])
        let names = try await repo.categories().map(\.name)
        #expect(!names.contains("Supermercado"))
        #expect(try await repo.deletedCategories() == ["Supermercado": "Comida"])

        // New movements that the rules would send to the deleted category go to the target.
        try await repo.upsert(transactions: [.fixture("2", "2024-06-06", -20, title: "Lidl")])
        #expect(try await repo.transactions().first { $0.id == "2" }?.category == "Comida")
        #expect(try await !repo.categories().map(\.name).contains("Supermercado"))

        // Deleting the target too follows the chain.
        try await repo.deleteCategory("Comida", reassignTo: "Compras")
        #expect(try await repo.deletedCategories() == ["Supermercado": "Compras", "Comida": "Compras"])
        try await repo.recategorizeAll()
        #expect(try await repo.transactions().map(\.category) == ["Compras", "Compras"])

        await #expect(throws: RepositoryError.sameCategory) { try await repo.deleteCategory("Compras", reassignTo: "Compras") }
        await #expect(throws: RepositoryError.categoryNotFound("Nada")) { try await repo.deleteCategory("Nada", reassignTo: "Compras") }
    }

    @Test("a change in the shared rules recategorizes automatic movements")
    func rulesFingerprint() async throws {
        let repo = try makeRepository()
        try await repo.upsert(transactions: [.fixture("1", "2024-06-05", -30, title: "Tienda Nueva")])
        #expect(try await repo.transactions().first?.category == "Otros gastos")
        var spec = CategorySpec.bundled
        spec.merchantRules.insert(.init(pattern: "tienda nueva", category: "Compras"), at: 0)
        await repo.setCategorySpec(spec)
        #expect(try await repo.transactions().first?.category == "Otros gastos")
        _ = try await repo.categories()
        #expect(try await repo.transactions().first?.category == "Compras")
    }

    @Test("budgets: the month overrides '*', zero deletes")
    func budgets() async throws {
        let repo = try makeRepository()
        let june = YearMonth(iso: "2024-06")!
        try await repo.setBudget(1000, category: BudgetKey.total)
        try await repo.setBudget(300, category: "Supermercado")
        try await repo.setBudget(1200, category: BudgetKey.total, month: june)
        try await repo.setBudget(50, category: "Viajes", month: june)
        #expect(try await repo.budgets(for: june) == [BudgetKey.total: 1200, "Supermercado": 300, "Viajes": 50])
        #expect(try await repo.budgets(for: YearMonth(iso: "2024-07")!) == [BudgetKey.total: 1000, "Supermercado": 300])

        try await repo.setBudget(350, category: "Supermercado")
        try await repo.setBudget(0, category: "Viajes", month: june)
        try await repo.setBudget(nil, category: BudgetKey.total, month: june)
        #expect(try await repo.budgets(for: june) == [BudgetKey.total: 1000, "Supermercado": 350])
        #expect(try await repo.allBudgets().count == 2)
    }

    @Test("portfolio: positions are replaced and there is one snapshot per day")
    func portfolio() async throws {
        let repo = try makeRepository()
        let utc = TimeZone(identifier: "UTC")!
        let morning = ISOTimestamp.parse("2024-06-05T08:00:00Z")!
        let snapshot = PortfolioSnapshot(
            takenAt: morning,
            positions: [
                Position(isin: "A", name: "Alfa", quantity: 2, averageCost: 10, price: 12),
                Position(isin: "B", name: "Beta", quantity: 1, averageCost: 100, price: 90),
            ],
            cash: 500)
        try await repo.savePortfolio(snapshot, timeZone: utc)
        var later = snapshot
        later.takenAt = morning.addingTimeInterval(3600)
        later.positions = [Position(isin: "B", name: "Beta", quantity: 1, averageCost: 100, price: 95)]
        later.cash = 450
        try await repo.savePortfolio(later, timeZone: utc)
        var tomorrow = later
        tomorrow.takenAt = morning.addingTimeInterval(86_400)
        try await repo.savePortfolio(tomorrow, timeZone: utc)

        #expect(try await repo.positions().map(\.isin) == ["B"])
        let snapshots = try await repo.snapshots()
        #expect(snapshots.map(\.day.iso) == ["2024-06-05", "2024-06-06"])
        #expect(snapshots.first?.cash == 450)
        #expect(snapshots.first?.invested == 95)
        #expect(snapshots.first?.total == 545)
    }

    @Test("sync log, newest first")
    func syncLog() async throws {
        let repo = try makeRepository()
        let start = Date(timeIntervalSince1970: 1_700_000_000)
        try await repo.logSync(startedAt: start, finishedAt: start, outcome: "ok", newCount: 3)
        try await repo.logSync(startedAt: start.addingTimeInterval(60), finishedAt: start, outcome: "failed", message: "x")
        let log = try await repo.syncLog()
        #expect(log.map(\.outcome) == ["failed", "ok"])
        #expect(log.last?.newCount == 3)
    }

    @Test("daily_plan.json through the repository, like the Python test through SQLite")
    func dailyPlanFixture() async throws {
        for c in try StoreFixtures.cases("daily_plan.json") {
            let repo = try makeRepository()
            let rows = (c["transactions"]?.arrayValue ?? []).map { tx in
                ImportedTransaction(
                    id: tx["id"]?.stringValue ?? "", timestamp: ISOTimestamp.parse(tx["timestamp"]?.stringValue ?? "")!,
                    date: CalendarDay(iso: tx["date"]?.stringValue ?? "")!, title: tx["title"]?.stringValue ?? "",
                    subtitle: tx["subtitle"]?.stringValue ?? "", eventType: tx["event_type"]?.stringValue ?? "",
                    amount: tx["amount"]?.doubleValue ?? 0, currency: tx["currency"]?.stringValue ?? "EUR")
            }
            try await repo.upsert(transactions: rows)
            for (id, category) in c["manualCategories"]?.objectValue ?? [:] {
                try await repo.setCategory(transactionID: id, category: category.stringValue ?? "")
            }
            for (category, amount) in c["budgets"]?.objectValue ?? [:] {
                try await repo.setBudget(amount.doubleValue, category: category)
            }
            let month = try #require(YearMonth(iso: c["month"]?.stringValue ?? ""))
            let today = try #require(CalendarDay(iso: c["today"]?.stringValue ?? ""))
            let plan = try await repo.dailyPlan(month: month, today: today)
            let name = c["name"]?.stringValue ?? "?"
            let expected = try #require(c["expected"])
            #expect(StoreFixtures.close(plan.budget, expected["budget"]?.doubleValue), "\(name) budget")
            #expect(StoreFixtures.close(plan.spent, expected["spent"]?.doubleValue), "\(name) spent")
            #expect(StoreFixtures.close(plan.fixedExpected, expected["fixed_expected"]?.doubleValue), "\(name)")
            #expect(StoreFixtures.close(plan.perDay, expected["per_day"]?.doubleValue), "\(name) per_day")
            #expect(StoreFixtures.close(plan.todayLeft, expected["today_left"]?.doubleValue), "\(name) today_left")
            #expect(StoreFixtures.close(plan.pace, expected["pace"]?.doubleValue), "\(name) pace")
            #expect(plan.categories.count == expected["categories"]?.arrayValue?.count, "\(name) categories")
        }
    }
}

enum StoreFixtures {
    static let directory: URL = {
        var url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        while url.pathComponents.count > 1 {
            let candidate = url.appendingPathComponent("shared/fixtures")
            if FileManager.default.fileExists(atPath: candidate.path) { return candidate }
            url.deleteLastPathComponent()
        }
        preconditionFailure("shared/fixtures not found")
    }()

    static func cases(_ name: String) throws -> [JSONValue] {
        try JSONValue(data: Data(contentsOf: directory.appendingPathComponent(name)))["cases"]?.arrayValue ?? []
    }

    static func close(_ a: Double?, _ b: Double?) -> Bool {
        switch (a, b) {
        case (nil, nil): true
        case let (a?, b?): abs(a - b) <= max(1e-9 * max(abs(a), abs(b)), 1e-6)
        default: false
        }
    }
}
