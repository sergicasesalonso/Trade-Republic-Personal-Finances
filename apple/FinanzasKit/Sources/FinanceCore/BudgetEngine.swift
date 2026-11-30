import Foundation

/// Special budget keys (same values as `finanzas/db.py`).
public enum BudgetKey {
    /// Monthly spending limit.
    public static let total = "__TOTAL__"
    /// Monthly savings goal.
    public static let savings = "__AHORRO__"

    public static func isSpecial(_ key: String) -> Bool { key == total || key == savings }
}

/// Income, spending, net investment and savings of one month.
public struct MonthlySummary: Sendable, Hashable, Identifiable {
    public var month: YearMonth
    public var income: Double
    public var expenses: Double
    public var investment: Double
    public var savings: Double
    /// `savings / income`, or 0 without income.
    public var savingsRate: Double

    public var id: YearMonth { month }
}

/// Net spending of a category (positive numbers).
public struct CategorySpending: Sendable, Hashable, Identifiable {
    public var category: String
    public var amount: Double

    public var id: String { category }
}

/// Fixed costs of a month: already paid and reserved.
public struct FixedCosts: Sendable, Hashable {
    public var paid: Double
    /// What is reserved for the month: `max(paid, average of the 3 previous months)`.
    public var expected: Double
}

/// Spending of one day and the running total of the month.
public struct DailySpending: Sendable, Hashable, Identifiable {
    public var day: CalendarDay
    public var amount: Double
    public var cumulative: Double

    public var id: CalendarDay { day }
}

/// Port of `finanzas/budget.py`: monthly overview, targets and the daily budget.
public struct BudgetEngine: Sendable {
    struct Row: Sendable {
        var day: CalendarDay
        var month: YearMonth
        var amount: Double
        var category: String
        var kind: CategoryKind
        var fixed: Bool
        var baseline: Bool
    }

    let rows: [Row]

    /// - Parameters:
    ///   - transactions: categorized movements.
    ///   - categories: kind and fixed flag per category; unknown names are non-fixed spending.
    public init(transactions: [Transaction], categories: CategoryTable) {
        rows = transactions.map { tx in
            Row(
                day: tx.date, month: tx.month, amount: tx.amount, category: tx.category,
                kind: categories.kind(of: tx.category), fixed: categories.isFixed(tx.category),
                baseline: categories.isBaseline(tx.category))
        }
    }

    init(rows: [Row]) {
        self.rows = rows
    }

    // MARK: - Basic sums

    /// Net spending (positive) of the expense movements.
    static func spending<S: Sequence>(_ rows: S) -> Double where S.Element == Row {
        -rows.reduce(0.0) { $1.kind == .expense ? $0 + $1.amount : $0 }
    }

    /// Recurring income: only `baseline` categories (salary, interest...), so one-off
    /// Bizums, refunds or dividends do not inflate the month's budget.
    static func baselineIncome<S: Sequence>(_ rows: S) -> Double where S.Element == Row {
        rows.reduce(0.0) { $1.kind == .income && $1.baseline ? $0 + $1.amount : $0 }
    }

    // MARK: - Overview

    /// Income, spending, investment and savings per month, oldest first.
    public func monthlyOverview() -> [MonthlySummary] {
        BudgetEngine.overview(rows)
    }

    static func overview(_ rows: [Row]) -> [MonthlySummary] {
        let byMonth = Dictionary(grouping: rows, by: \.month)
        return byMonth.keys.sorted().map { month in
            let items = byMonth[month] ?? []
            var sums: [CategoryKind: Double] = [:]
            for row in items { sums[row.kind, default: 0] += row.amount }
            let income = sums[.income] ?? 0
            let expenses = -(sums[.expense] ?? 0)
            let savings = income - expenses
            return MonthlySummary(
                month: month, income: income, expenses: expenses, investment: -(sums[.investment] ?? 0),
                savings: savings, savingsRate: income > 0 ? savings / income : 0)
        }
    }

    /// Spending per category (only categories with positive net spending), largest first.
    /// - Parameter month: restricts to one month; `nil` uses every movement.
    public func spendingByCategory(month: YearMonth? = nil) -> [CategorySpending] {
        BudgetEngine.byCategory(rows.filter { month == nil || $0.month == month })
    }

    static func byCategory(_ rows: [Row]) -> [CategorySpending] {
        var sums: [String: Double] = [:]
        for row in rows where row.kind == .expense { sums[row.category, default: 0] += row.amount }
        return sums.keys.sorted()
            .map { CategorySpending(category: $0, amount: -(sums[$0] ?? 0)) }
            .filter { $0.amount > 0 }
            .stableSorted { $0.amount > $1.amount }
    }

    // MARK: - Expectations

    /// Recurring (baseline) income of the month or, if higher, its average over the
    /// 3 previous months with data.
    public func expectedIncome(month: YearMonth) -> Double {
        let this = BudgetEngine.baselineIncome(rows.lazy.filter { $0.month == month })
        let previousMonths = Set(rows.map(\.month)).filter { $0 < month }.sorted().suffix(3)
        let average =
            previousMonths.isEmpty
            ? 0
            : previousMonths.reduce(0.0) { total, m in total + BudgetEngine.baselineIncome(rows.lazy.filter { $0.month == m }) }
                / Double(previousMonths.count)
        return max(this, average)
    }

    /// Fixed costs already paid this month and those expected for it. The expected
    /// amount is what is paid or, if higher, the 3-month average, so the rent is
    /// reserved even before it is charged.
    public func expectedFixed(month: YearMonth) -> FixedCosts {
        let fixed = rows.filter(\.fixed)
        let paid = BudgetEngine.spending(fixed.lazy.filter { $0.month == month })
        let previousMonths = Set(rows.map(\.month)).filter { $0 < month }.sorted().suffix(3)
        let average =
            previousMonths.isEmpty
            ? 0
            : previousMonths.reduce(0.0) { total, m in total + BudgetEngine.spending(fixed.lazy.filter { $0.month == m }) }
                / Double(previousMonths.count)
        return FixedCosts(paid: paid, expected: max(paid, average))
    }

    // MARK: - Daily plan

    /// How much can be spent per day to meet the month's target.
    ///
    /// Fixed costs are reserved from the budget; the rest is split over the days
    /// left. The daily amount uses spending from *before* `today`, so it does not
    /// move during the day.
    /// - Parameter budgets: effective budgets of the month (category, `__TOTAL__` or `__AHORRO__` → amount).
    public func dailyPlan(budgets: [String: Double], month: YearMonth, today: CalendarDay) -> DailyPlan {
        let start = month.firstDay
        let end = month.lastDay
        let monthRows = rows.filter { $0.month == month }
        let variable = monthRows.filter { !$0.fixed }
        let daysTotal = start.days(to: end) + 1
        let ref = min(max(today, start), end)
        let daysLeft = today <= end ? ref.days(to: end) + 1 : 0

        let spent = BudgetEngine.spending(monthRows)
        let variableSpent = BudgetEngine.spending(variable)
        let variableBefore = BudgetEngine.spending(variable.lazy.filter { $0.day < ref })
        let spentToday = today <= end ? BudgetEngine.spending(variable.lazy.filter { $0.day == ref }) : 0
        let fixed = expectedFixed(month: month)

        let budget: Double?
        let source: BudgetSource
        if let total = budgets[BudgetKey.total] {
            budget = total
            source = .monthlyLimit
        } else if let goal = budgets[BudgetKey.savings] {
            let income = expectedIncome(month: month)
            budget = max(income - goal, 0)
            source = .savingsGoal(expectedIncome: income, goal: goal)
        } else {
            let sum = budgets.filter { !BudgetKey.isSpecial($0.key) }.values.reduce(0, +)
            budget = sum != 0 ? sum : nil
            source = sum != 0 ? .categoryLimits : .noTarget
        }

        var variableBudget: Double?
        var remaining: Double?
        var perDay: Double?
        var todayLeft: Double?
        var pace: Double?
        if let budget {
            let available = max(budget - fixed.expected, 0)
            variableBudget = available
            remaining = available - variableSpent
            if daysLeft > 0 {
                let daily = max(available - variableBefore, 0) / Double(daysLeft)
                perDay = daily
                todayLeft = daily - spentToday
            }
            pace = available * Double(start.days(to: ref) + 1) / Double(daysTotal)
        }

        let byCategory = Dictionary(
            uniqueKeysWithValues: BudgetEngine.byCategory(monthRows).map { ($0.category, $0.amount) })
        let categoryRows = budgets.keys.sorted().filter { !BudgetKey.isSpecial($0) }.map { category in
            let limit = budgets[category] ?? 0
            let used = byCategory[category] ?? 0
            return CategoryBudgetStatus(
                category: category, limit: limit, spent: used, remaining: limit - used,
                usage: limit != 0 ? used / limit : 0,
                perDay: daysLeft > 0 ? max(limit - used, 0) / Double(daysLeft) : 0)
        }

        return DailyPlan(
            month: month, budget: budget, budgetSource: source, spent: spent, fixedPaid: fixed.paid,
            fixedExpected: fixed.expected, variableBudget: variableBudget, variableSpent: variableSpent,
            spentToday: spentToday, daysTotal: daysTotal, daysLeft: daysLeft, remaining: remaining,
            perDay: perDay, todayLeft: todayLeft, pace: pace,
            categories: categoryRows.stableSorted { $0.usage > $1.usage })
    }

    // MARK: - Cumulative

    /// Spending per day of the month and its running total, to compare with the ideal pace.
    /// - Parameter variableOnly: leave fixed costs out (default).
    public func cumulativeSpending(month: YearMonth, variableOnly: Bool = true) -> [DailySpending] {
        var perDay: [CalendarDay: Double] = [:]
        for row in rows where row.month == month && row.kind == .expense && !(variableOnly && row.fixed) {
            perDay[row.day, default: 0] -= row.amount
        }
        var running = 0.0
        return month.days.map { day in
            let amount = perDay[day] ?? 0
            running += amount
            return DailySpending(day: day, amount: amount, cumulative: running)
        }
    }
}

extension Array {
    /// Sort that keeps the original order of equal elements (pandas does for small frames).
    func stableSorted(by areInIncreasingOrder: (Element, Element) -> Bool) -> [Element] {
        enumerated()
            .sorted { lhs, rhs in
                if areInIncreasingOrder(lhs.element, rhs.element) { return true }
                if areInIncreasingOrder(rhs.element, lhs.element) { return false }
                return lhs.offset < rhs.offset
            }
            .map(\.element)
    }
}
