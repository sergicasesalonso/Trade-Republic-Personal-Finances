import Foundation

/// A money movement read from the Trade Republic timeline, before categorization
/// (the `row` of `finanzas/importer.py`).
public struct ImportedTransaction: Sendable, Hashable, Identifiable {
    public var id: String
    public var timestamp: Date
    /// Local date in the importer's time zone.
    public var date: CalendarDay
    public var title: String
    public var subtitle: String
    /// Upper-cased Trade Republic `eventType`.
    public var eventType: String
    public var amount: Double
    public var currency: String
    /// Category hint from the item's `icon` (`groceries`...), if any.
    public var categoryHint: String?

    public init(
        id: String, timestamp: Date, date: CalendarDay, title: String, subtitle: String = "",
        eventType: String, amount: Double, currency: String = "EUR", categoryHint: String? = nil
    ) {
        self.id = id
        self.timestamp = timestamp
        self.date = date
        self.title = title
        self.subtitle = subtitle
        self.eventType = eventType
        self.amount = amount
        self.currency = currency
        self.categoryHint = categoryHint
    }
}

/// A categorized movement, as the budget engine and the UI consume it.
public struct Transaction: Sendable, Hashable, Identifiable {
    public var id: String
    public var timestamp: Date
    public var date: CalendarDay
    public var title: String
    public var subtitle: String
    public var eventType: String
    public var amount: Double
    public var currency: String
    public var category: String
    /// The user set the category by hand; rules no longer change it.
    public var categoryManual: Bool
    public var merchant: String
    public var categoryHint: String?

    public var month: YearMonth { date.yearMonth }

    public init(
        id: String, timestamp: Date, date: CalendarDay, title: String, subtitle: String = "",
        eventType: String, amount: Double, currency: String = "EUR", category: String,
        categoryManual: Bool = false, merchant: String? = nil, categoryHint: String? = nil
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
        self.merchant = merchant ?? title
        self.categoryHint = categoryHint
    }

    public init(_ imported: ImportedTransaction, category: String, categoryManual: Bool = false, merchant: String? = nil) {
        self.init(
            id: imported.id, timestamp: imported.timestamp, date: imported.date, title: imported.title,
            subtitle: imported.subtitle, eventType: imported.eventType, amount: imported.amount,
            currency: imported.currency, category: category, categoryManual: categoryManual, merchant: merchant,
            categoryHint: imported.categoryHint)
    }
}

/// Port of `finanzas/importer.py::event_to_row`: turns timeline events into movements.
public struct EventImporter: Sendable {
    public let timeZone: TimeZone
    private let skipEventTypes: Set<String>
    private let skipStatuses: Set<String>
    private let hints: Categorizer

    public init(spec: CategorySpec = .bundled, timeZone: TimeZone = .current) {
        self.timeZone = timeZone
        skipEventTypes = spec.importFilter.skipEventTypes
        skipStatuses = spec.importFilter.skipStatuses
        hints = Categorizer(spec: CategorySpec(iconHints: spec.iconHints))
    }

    /// The movement for `event`, or `nil` when it is not a real money movement
    /// (no amount, zero, failed/verification events, cancelled, bad timestamp).
    public func transaction(from event: JSONValue) -> ImportedTransaction? {
        let amountObject = event["amount"]
        guard let amount = amountObject?["value"]?.doubleValue, amount != 0 else { return nil }
        let eventType = (event["eventType"]?.stringValue ?? "").uppercased()
        if skipEventTypes.contains(eventType) { return nil }
        if skipStatuses.contains((event["status"]?.stringValue ?? "").uppercased()) { return nil }
        guard let raw = event["timestamp"]?.stringValue,
            let when = ISOTimestamp.parse(raw, timeZone: timeZone),
            let id = event["id"]?.stringValue
        else { return nil }
        return ImportedTransaction(
            id: id,
            timestamp: when,
            date: CalendarDay(date: when, timeZone: timeZone),
            title: nonEmpty(event["title"]) ?? "",
            subtitle: nonEmpty(event["subtitle"]) ?? "",
            eventType: eventType,
            amount: amount,
            currency: nonEmpty(amountObject?["currency"]) ?? "EUR",
            categoryHint: hints.iconHint(from: event["icon"]?.stringValue)
        )
    }

    /// Movements for every event that is one, in input order.
    public func transactions(from events: [JSONValue]) -> [ImportedTransaction] {
        events.compactMap(transaction(from:))
    }

    /// Python's `value or default`: empty strings and `null` fall back.
    private func nonEmpty(_ value: JSONValue?) -> String? {
        guard let text = value?.stringValue, !text.isEmpty else { return nil }
        return text
    }
}

/// One holding in the securities account.
public struct Position: Sendable, Hashable, Identifiable {
    public var isin: String
    public var name: String
    public var quantity: Double
    public var averageCost: Double?
    /// Last price; `nil` when no ticker answered in time.
    public var price: Double?
    /// `price × quantity` rounded to cents; `nil` without a price.
    public var value: Double?

    public var id: String { isin }

    public init(isin: String, name: String, quantity: Double, averageCost: Double?, price: Double?, value: Double? = nil) {
        self.isin = isin
        self.name = name
        self.quantity = quantity
        self.averageCost = averageCost
        self.price = price
        self.value = value ?? price.map { Position.roundCents($0 * quantity) }
    }

    /// Half-up rounding to cents, like pytr's `Decimal.quantize(ROUND_HALF_UP)`.
    public static func roundCents(_ value: Double) -> Double {
        (value * 100).rounded(.toNearestOrAwayFromZero) / 100
    }
}

/// The portfolio at a point in time: positions plus cash.
public struct PortfolioSnapshot: Sendable, Hashable {
    public var takenAt: Date
    public var positions: [Position]
    public var cash: Double?
    public var currency: String

    /// Sum of position values (positions without price count as 0).
    public var invested: Double { positions.reduce(0) { $0 + ($1.value ?? 0) } }

    public init(takenAt: Date, positions: [Position], cash: Double?, currency: String = "EUR") {
        self.takenAt = takenAt
        self.positions = positions
        self.cash = cash
        self.currency = currency
    }
}
