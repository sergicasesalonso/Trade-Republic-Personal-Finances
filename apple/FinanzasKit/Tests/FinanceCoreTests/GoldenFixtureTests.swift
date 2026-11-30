import FinanceCore
import Foundation
import Testing

/// Runs every case of `shared/fixtures`, like `tests/test_shared_fixtures.py`.
@Suite("Golden fixtures")
struct GoldenFixtureTests {
    let spec = CategorySpec.bundled

    @Test("categorize.json")
    func categorize() throws {
        let cases = try SharedFixtures.cases("categorize.json")
        #expect(!cases.isEmpty)
        for c in cases {
            let rules = (c["userRules"]?.arrayValue ?? []).map {
                UserRule(pattern: $0["pattern"]?.stringValue ?? "", category: $0["category"]?.stringValue ?? "")
            }
            let categorizer = Categorizer(spec: spec, userRules: rules)
            let title = c["title"]?.stringValue
            let got = categorizer.categorize(
                title: title, eventType: c["eventType"]?.stringValue, amount: c["amount"]?.doubleValue)
            #expect(got == c["expected"]?.stringValue, "\(title ?? "") / \(c["eventType"]?.stringValue ?? "")")
        }
    }

    @Test("events.json")
    func events() throws {
        let cases = try SharedFixtures.cases("events.json")
        #expect(!cases.isEmpty)
        let importer = EventImporter(spec: spec, timeZone: .current)
        for c in cases {
            let event = try #require(c["event"])
            let id = event["id"]?.stringValue ?? "?"
            let row = importer.transaction(from: event)
            guard let expected = c["expected"], !expected.isNull else {
                #expect(row == nil, "\(id) should be skipped")
                continue
            }
            let got = try #require(row, "\(id) should be imported")
            #expect(got.id == expected["id"]?.stringValue, "\(id)")
            #expect(got.date.iso == expected["date"]?.stringValue, "\(id)")
            #expect(got.title == expected["title"]?.stringValue, "\(id)")
            #expect(got.subtitle == expected["subtitle"]?.stringValue, "\(id)")
            #expect(got.eventType == expected["event_type"]?.stringValue, "\(id)")
            #expect(got.amount == expected["amount"]?.doubleValue, "\(id)")
            #expect(got.currency == expected["currency"]?.stringValue, "\(id)")
        }
    }

    @Test("daily_plan.json")
    func dailyPlan() throws {
        let cases = try SharedFixtures.cases("daily_plan.json")
        #expect(!cases.isEmpty)
        for c in cases {
            let name = c["name"]?.stringValue ?? "?"
            let plan = try GoldenFixtureTests.plan(for: c, spec: spec)
            try GoldenFixtureTests.check(plan, against: try #require(c["expected"]), name: name)
        }
    }

    @Test("merchants.json (when present)")
    func merchants() throws {
        guard SharedFixtures.exists("merchants.json") else { return }
        let normalizer = MerchantNormalizer(spec: spec)
        for c in try SharedFixtures.cases("merchants.json") {
            let input = (c["title"] ?? c["input"])?.stringValue ?? ""
            let expected = (c["expected"] ?? c["merchant"])?.stringValue
            #expect(normalizer.normalize(input) == expected, "\(input)")
        }
    }

    /// Categorizes the case's movements like the Python test does through the database:
    /// rules from the spec, `manualCategories` by id, kind and fixed from the spec.
    static func plan(for c: JSONValue, spec: CategorySpec) throws -> DailyPlan {
        let categorizer = Categorizer(spec: spec)
        let manual = c["manualCategories"]?.objectValue ?? [:]
        let transactions = try (c["transactions"]?.arrayValue ?? []).map { tx -> Transaction in
            let id = try #require(tx["id"]?.stringValue)
            let date = try #require(CalendarDay(iso: tx["date"]?.stringValue ?? ""))
            let title = tx["title"]?.stringValue ?? ""
            let eventType = tx["event_type"]?.stringValue ?? ""
            let amount = tx["amount"]?.doubleValue ?? 0
            let category =
                manual[id]?.stringValue ?? categorizer.categorize(title: title, eventType: eventType, amount: amount)
            return Transaction(
                id: id, timestamp: ISOTimestamp.parse(tx["timestamp"]?.stringValue ?? "") ?? Date(),
                date: date, title: title, eventType: eventType, amount: amount, category: category,
                categoryManual: manual[id] != nil)
        }
        let budgets = (c["budgets"]?.objectValue ?? [:]).compactMapValues(\.doubleValue)
        let month = try #require(YearMonth(iso: c["month"]?.stringValue ?? ""))
        let today = try #require(CalendarDay(iso: c["today"]?.stringValue ?? ""))
        let engine = BudgetEngine(transactions: transactions, categories: CategoryTable(spec: spec))
        return engine.dailyPlan(budgets: budgets, month: month, today: today)
    }

    static func check(_ plan: DailyPlan, against expected: JSONValue, name: String) throws {
        let fields: [String: Double?] = [
            "budget": plan.budget,
            "spent": plan.spent,
            "fixed_paid": plan.fixedPaid,
            "fixed_expected": plan.fixedExpected,
            "variable_budget": plan.variableBudget,
            "variable_spent": plan.variableSpent,
            "spent_today": plan.spentToday,
            "days_total": Double(plan.daysTotal),
            "days_left": Double(plan.daysLeft),
            "remaining": plan.remaining,
            "per_day": plan.perDay,
            "today_left": plan.todayLeft,
            "pace": plan.pace,
        ]
        for (key, value) in expected.objectValue ?? [:] {
            if key == "categories" {
                let rows = value.arrayValue ?? []
                #expect(plan.categories.count == rows.count, "\(name): categories")
                for (got, want) in zip(plan.categories, rows) {
                    #expect(got.category == want["categoria"]?.stringValue, "\(name)")
                    #expect(SharedFixtures.close(got.limit, want["limite"]?.doubleValue), "\(name) limite")
                    #expect(SharedFixtures.close(got.spent, want["gastado"]?.doubleValue), "\(name) gastado")
                    #expect(SharedFixtures.close(got.remaining, want["restante"]?.doubleValue), "\(name) restante")
                    #expect(SharedFixtures.close(got.usage, want["uso"]?.doubleValue), "\(name) uso")
                    #expect(SharedFixtures.close(got.perDay, want["por_dia"]?.doubleValue), "\(name) por_dia")
                }
                continue
            }
            let got = try #require(fields[key], "\(name): unknown field \(key)")
            #expect(SharedFixtures.close(got, value.doubleValue), "\(name): \(key) = \(String(describing: got))")
        }
    }
}
