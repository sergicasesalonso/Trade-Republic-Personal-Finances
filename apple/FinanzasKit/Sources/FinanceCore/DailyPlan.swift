import Foundation

/// Where the month's spending budget comes from.
public enum BudgetSource: Sendable, Hashable, CustomStringConvertible {
    /// `__TOTAL__`: an explicit monthly spending limit.
    case monthlyLimit
    /// `__AHORRO__`: expected income minus the savings goal.
    case savingsGoal(expectedIncome: Double, goal: Double)
    /// The sum of the per-category limits.
    case categoryLimits
    /// No target at all.
    case noTarget

    /// Spanish text for the UI.
    public var description: String {
        switch self {
        case .monthlyLimit:
            "límite de gasto mensual"
        case .savingsGoal(let income, let goal):
            "ingresos previstos (\(Money.format(income))) − objetivo de ahorro (\(Money.format(goal)))"
        case .categoryLimits:
            "suma de los límites por categoría"
        case .noTarget:
            "sin objetivo"
        }
    }
}

/// Budget status of one category with a limit.
public struct CategoryBudgetStatus: Sendable, Hashable, Identifiable {
    public var category: String
    public var limit: Double
    public var spent: Double
    public var remaining: Double
    /// `spent / limit` (0 when the limit is 0).
    public var usage: Double
    /// What can still be spent per day in this category.
    public var perDay: Double

    public var id: String { category }

    public init(category: String, limit: Double, spent: Double, remaining: Double, usage: Double, perDay: Double) {
        self.category = category
        self.limit = limit
        self.spent = spent
        self.remaining = remaining
        self.usage = usage
        self.perDay = perDay
    }
}

/// How much can be spent per day to meet the month's target (`budget.py::DailyPlan`).
public struct DailyPlan: Sendable, Hashable {
    public var month: YearMonth
    /// Maximum spending for the month; `nil` without a target.
    public var budget: Double?
    public var budgetSource: BudgetSource
    /// Spent in the month (fixed + variable).
    public var spent: Double
    /// Fixed costs already paid.
    public var fixedPaid: Double
    /// Fixed costs reserved for the month.
    public var fixedExpected: Double
    /// Budget for day-to-day spending (without fixed costs).
    public var variableBudget: Double?
    public var variableSpent: Double
    /// Variable spending of today.
    public var spentToday: Double
    public var daysTotal: Int
    /// Days left, including today (0 once the month is over).
    public var daysLeft: Int
    /// What is left for variable spending.
    public var remaining: Double?
    /// What can be spent each day from today on.
    public var perDay: Double?
    /// What is left for today.
    public var todayLeft: Double?
    /// "Ideal" cumulative variable spending at the end of today.
    public var pace: Double?
    /// Categories with a limit, most used first.
    public var categories: [CategoryBudgetStatus]

    public init(
        month: YearMonth, budget: Double?, budgetSource: BudgetSource, spent: Double, fixedPaid: Double,
        fixedExpected: Double, variableBudget: Double?, variableSpent: Double, spentToday: Double, daysTotal: Int,
        daysLeft: Int, remaining: Double?, perDay: Double?, todayLeft: Double?, pace: Double?,
        categories: [CategoryBudgetStatus]
    ) {
        self.month = month
        self.budget = budget
        self.budgetSource = budgetSource
        self.spent = spent
        self.fixedPaid = fixedPaid
        self.fixedExpected = fixedExpected
        self.variableBudget = variableBudget
        self.variableSpent = variableSpent
        self.spentToday = spentToday
        self.daysTotal = daysTotal
        self.daysLeft = daysLeft
        self.remaining = remaining
        self.perDay = perDay
        self.todayLeft = todayLeft
        self.pace = pace
        self.categories = categories
    }
}
