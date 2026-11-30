import FinanceCore
import Foundation
import Testing

extension Transaction {
    /// Test factory: only the fields the engine reads matter.
    static func fixture(
        _ id: String, _ date: String, _ amount: Double, _ category: String, title: String = "X"
    ) -> Transaction {
        let day = CalendarDay(iso: date)!
        return Transaction(
            id: id, timestamp: ISOTimestamp.parse(date + "T12:00:00Z")!, date: day, title: title,
            eventType: "TEST", amount: amount, category: category)
    }
}

@Suite("BudgetEngine")
struct BudgetEngineTests {
    let table = CategoryTable(spec: .bundled)

    func month(_ iso: String) -> YearMonth { YearMonth(iso: iso)! }
    func day(_ iso: String) -> CalendarDay { CalendarDay(iso: iso)! }

    var sample: [Transaction] {
        [
            .fixture("1", "2024-03-01", 2000, "Nómina e ingresos"),
            .fixture("2", "2024-03-02", -700, "Vivienda"),
            .fixture("3", "2024-03-05", -100, "Supermercado"),
            .fixture("4", "2024-03-06", 20, "Supermercado"),
            .fixture("5", "2024-03-07", -300, "Inversión"),
            .fixture("6", "2024-03-08", -50, "Movimientos internos"),
            .fixture("7", "2024-04-01", 1000, "Nómina e ingresos"),
            .fixture("8", "2024-04-03", -500, "Vivienda"),
            .fixture("9", "2024-04-03", -40, "Categoría nueva"),
            .fixture("10", "2024-05-02", -30, "Restaurantes y bares"),
        ]
    }

    @Test("monthly overview")
    func overview() {
        let rows = BudgetEngine(transactions: sample, categories: table).monthlyOverview()
        #expect(rows.map(\.month.iso) == ["2024-03", "2024-04", "2024-05"])
        let march = rows[0]
        #expect(march.income == 2000)
        #expect(march.expenses == 780)
        #expect(march.investment == 300)
        #expect(march.savings == 1220)
        #expect(abs(march.savingsRate - 0.61) < 1e-12)
        #expect(rows[2].savingsRate == 0)
    }

    @Test("spending by category")
    func byCategory() {
        let engine = BudgetEngine(transactions: sample, categories: table)
        let march = engine.spendingByCategory(month: month("2024-03"))
        #expect(march.map(\.category) == ["Vivienda", "Supermercado"])
        #expect(march.map(\.amount) == [700, 80])
        // Unknown categories count as spending.
        #expect(engine.spendingByCategory(month: month("2024-04")).map(\.category) == ["Vivienda", "Categoría nueva"])
        #expect(engine.spendingByCategory().first?.amount == 1200)
    }

    @Test("expected income and fixed costs use the 3 previous months")
    func expectations() {
        let engine = BudgetEngine(transactions: sample, categories: table)
        // May has no income yet: average of March and April.
        #expect(engine.expectedIncome(month: month("2024-05")) == 1500)
        #expect(engine.expectedIncome(month: month("2024-03")) == 2000)
        let may = engine.expectedFixed(month: month("2024-05"))
        #expect(may.paid == 0)
        #expect(may.expected == 600)
        let april = engine.expectedFixed(month: month("2024-04"))
        #expect(april.paid == 500)
        #expect(april.expected == 700)
    }

    @Test("expected income counts only baseline categories")
    func baselineIncome() {
        let txs: [Transaction] = [
            .fixture("1", "2024-04-01", 1000, "Nómina e ingresos"),
            .fixture("2", "2024-04-15", 400, "Reembolsos"),
            .fixture("3", "2024-05-01", 1200, "Nómina e ingresos"),
            .fixture("4", "2024-05-20", 900, "Dividendos"),
            .fixture("5", "2024-05-31", 10, "Intereses"),
            .fixture("6", "2024-06-03", 300, "Reembolsos"),
        ]
        let engine = BudgetEngine(transactions: txs, categories: table)
        // June has no baseline income yet: average of April (1000) and May (1210).
        #expect(engine.expectedIncome(month: month("2024-06")) == 1105)
        #expect(engine.expectedIncome(month: month("2024-05")) == 1210)
    }

    @Test("__TOTAL__ wins over __AHORRO__, which wins over category limits")
    func budgetPriority() {
        let engine = BudgetEngine(transactions: sample, categories: table)
        let may = month("2024-05")
        let today = day("2024-05-10")
        let all = engine.dailyPlan(
            budgets: [BudgetKey.total: 900, BudgetKey.savings: 100, "Supermercado": 50], month: may, today: today)
        #expect(all.budget == 900)
        #expect(all.budgetSource == .monthlyLimit)
        let savings = engine.dailyPlan(budgets: [BudgetKey.savings: 100, "Supermercado": 50], month: may, today: today)
        #expect(savings.budget == 1400)
        #expect(savings.budgetSource == .savingsGoal(expectedIncome: 1500, goal: 100))
        #expect(savings.budgetSource.description == "ingresos previstos (1.500,00 €) − objetivo de ahorro (100,00 €)")
        let tooMuch = engine.dailyPlan(budgets: [BudgetKey.savings: 5000], month: may, today: today)
        #expect(tooMuch.budget == 0)
        #expect(tooMuch.variableBudget == 0)
        let categories = engine.dailyPlan(budgets: ["Supermercado": 50, "Restaurantes y bares": 60], month: may, today: today)
        #expect(categories.budget == 110)
        #expect(categories.budgetSource == .categoryLimits)
        #expect(categories.categories.map(\.category) == ["Restaurantes y bares", "Supermercado"])
        let none = engine.dailyPlan(budgets: [:], month: may, today: today)
        #expect(none.budget == nil)
        #expect(none.budgetSource.description == "sin objetivo")
        #expect(none.perDay == nil && none.pace == nil && none.remaining == nil)
    }

    @Test("fixed costs are reserved and per-day uses spending before today")
    func fixedReserved() {
        let txs: [Transaction] = [
            .fixture("a", "2024-05-01", -600, "Vivienda"),
            .fixture("b", "2024-06-03", -60, "Supermercado"),
            .fixture("c", "2024-06-10", -25, "Supermercado"),
        ]
        let plan = BudgetEngine(transactions: txs, categories: table)
            .dailyPlan(budgets: [BudgetKey.total: 1200], month: month("2024-06"), today: day("2024-06-10"))
        #expect(plan.fixedPaid == 0)
        #expect(plan.fixedExpected == 600)
        #expect(plan.variableBudget == 600)
        #expect(plan.daysLeft == 21)
        #expect(plan.spentToday == 25)
        #expect(plan.perDay == 540.0 / 21)
        #expect(plan.todayLeft == 540.0 / 21 - 25)
        #expect(plan.remaining == 515.0)
        #expect(plan.pace == 200.0)
    }

    @Test("today before the month starts counts from the first day")
    func todayBeforeMonth() {
        let txs: [Transaction] = [.fixture("a", "2024-06-01", -10, "Supermercado")]
        let plan = BudgetEngine(transactions: txs, categories: table)
            .dailyPlan(budgets: [BudgetKey.total: 300], month: month("2024-06"), today: day("2024-05-20"))
        #expect(plan.daysLeft == 30)
        #expect(plan.spentToday == 10)
        #expect(plan.perDay == 10)
        #expect(plan.pace == 10)
    }

    @Test("a finished month has no daily amount")
    func monthOver() {
        let txs: [Transaction] = [.fixture("a", "2024-02-29", -10, "Supermercado")]
        let plan = BudgetEngine(transactions: txs, categories: table)
            .dailyPlan(budgets: ["Supermercado": 100], month: month("2024-02"), today: day("2024-03-15"))
        #expect(plan.daysTotal == 29)
        #expect(plan.daysLeft == 0)
        #expect(plan.spentToday == 0)
        #expect(plan.perDay == nil && plan.todayLeft == nil)
        #expect(plan.pace == 100)
        #expect(plan.categories.first?.perDay == 0)
        #expect(plan.categories.first?.usage == 0.1)
    }

    @Test("cumulative spending")
    func cumulative() {
        let engine = BudgetEngine(transactions: sample, categories: table)
        let variable = engine.cumulativeSpending(month: month("2024-03"))
        #expect(variable.count == 31)
        #expect(variable[4].amount == 100)
        #expect(variable[5].amount == -20)
        #expect(variable.last?.cumulative == 80)
        let all = engine.cumulativeSpending(month: month("2024-03"), variableOnly: false)
        #expect(all[1].cumulative == 700)
        #expect(all.last?.cumulative == 780)
    }
}
