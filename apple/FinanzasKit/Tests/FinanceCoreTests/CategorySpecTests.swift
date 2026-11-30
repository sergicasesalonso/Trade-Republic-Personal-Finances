import FinanceCore
import Foundation
import Testing

@Suite("CategorySpec and Categorizer")
struct CategorySpecTests {
    @Test("the bundled copy decodes and matches the shared file")
    func bundledMatchesShared() throws {
        let bundled = try CategorySpec.loadBundled()
        let shared = try CategorySpec.decode(
            from: Data(contentsOf: SharedFixtures.directory.deletingLastPathComponent().appendingPathComponent("categories.json")))
        #expect(bundled == shared)
        #expect(bundled.categories.count > 10)
        #expect(bundled.eventTypes["INTEREST_PAYOUT"] == "Intereses")
        #expect(bundled.importFilter.skipStatuses.contains("CANCELED"))
        #expect(bundled.textFirstEventTypes.contains("CARD_SUCCESSFUL_TRANSACTION"))
    }

    @Test("unknown keys are ignored and optional keys default")
    func tolerantDecoding() throws {
        let json = """
            {"version": 2, "somethingNew": {"a": 1},
             "categories": [{"name": "X", "kind": "rarisimo", "color": "#fff"}],
             "merchantRules": [{"pattern": "x", "category": "X", "priority": 3}],
             "iconHints": {"$comment": "c", "pattern": "sector-([a-z]+)", "categories": {"Food": "X"}},
             "merchantNormalization": {"$comment": "c", "steps": [
                {"pattern": "^paypal \\\\*", "replacement": ""},
                {"pattern": "\\\\s+\\\\d{4,}$", "replacement": "$1"}
             ], "titleCaseIfNoLowercase": true}}
            """
        let spec = try CategorySpec.decode(from: Data(json.utf8))
        #expect(spec.version == 2)
        #expect(spec.categories == [CategorySpec.Category(name: "X", kind: .expense)])
        #expect(spec.fallback.negative == "Otros gastos")
        #expect(spec.importFilter.skipEventTypes.isEmpty)
        #expect(spec.iconHints?.categories == ["food": "X"])
        #expect(spec.merchantNormalization.steps.count == 2)
        let normalizer = MerchantNormalizer(spec: spec)
        // Replacements are literal: "$1" is not a group reference.
        #expect(normalizer.normalize("PAYPAL *SPOTIFY  AB 123456") == "Spotify Ab$1")
        #expect(normalizer.normalize("PayPal *Spotify") == "Spotify")
        #expect(normalizer.normalize("  ") == "")
        let categorizer = Categorizer(spec: spec)
        #expect(categorizer.iconHint(from: "logos/SECTOR-FOOD/v2") == "food")
        #expect(categorizer.categorize(title: "?", eventType: nil, amount: -1, hint: "FOOD") == "X")
        #expect(categorizer.categorize(title: "?", eventType: nil, amount: -1, hint: "unknown") == "Otros gastos")
    }

    @Test("title case and empty results")
    func normalizerEdges() {
        let spec = CategorySpec(
            merchantNormalization: .init(steps: [.init(pattern: "^tienda$", replacement: "")], titleCaseIfNoLowercase: true))
        let normalizer = MerchantNormalizer(spec: spec)
        #expect(normalizer.normalize("BAR  PEPE\tCENTRO") == "Bar Pepe Centro")
        #expect(normalizer.normalize("Bar PEPE") == "Bar PEPE")
        #expect(normalizer.normalize("  TIENDA ") == "TIENDA")
        #expect(normalizer.normalize(nil) == "")
        #expect(MerchantNormalizer(spec: CategorySpec()).normalize(" a   b ") == "a b")
    }

    @Test("user rules win; invalid regex is literal and case-insensitive")
    func userRules() {
        let categorizer = Categorizer(
            spec: .bundled,
            userRules: [UserRule(pattern: "[unclosed", category: "Compras"), UserRule(pattern: "^bar pepe$", category: "Ocio")])
        #expect(categorizer.categorize(title: "Tienda [UNCLOSED] SL", eventType: "CARD_TRANSACTION", amount: -3) == "Compras")
        #expect(categorizer.categorize(title: "BAR PEPE", eventType: "CARD_TRANSACTION", amount: -3) == "Ocio")
        #expect(categorizer.categorize(title: "Bar Pepe 2", eventType: "CARD_TRANSACTION", amount: -3) == "Restaurantes y bares")
    }

    @Test("event type beats merchant rules unless the type is text-first")
    func ordering() {
        let categorizer = Categorizer()
        // INCOMING_TRANSFER is not text-first: the event type wins over "Mercadona".
        #expect(categorizer.categorize(title: "Mercadona", eventType: "incoming_transfer", amount: 10) == "Nómina e ingresos")
        // OUTGOING_TRANSFER is text-first.
        #expect(categorizer.categorize(title: "Alquiler", eventType: "OUTGOING_TRANSFER", amount: -700) == "Vivienda")
        // Unknown type: merchant rules, then the sign.
        #expect(categorizer.categorize(title: "Netflix", eventType: nil, amount: -12) == "Ocio y suscripciones")
        #expect(categorizer.categorize(title: nil, eventType: nil, amount: 5) == "Nómina e ingresos")
        #expect(categorizer.categorize(title: nil, eventType: nil, amount: nil) == "Otros gastos")
        #expect(categorizer.categorize(title: "", eventType: "", amount: 0) == "Otros gastos")
    }
}

@Suite("Dates and timestamps")
struct DateTests {
    let madrid = TimeZone(identifier: "Europe/Madrid")!
    let utc = TimeZone(identifier: "UTC")!

    @Test("timestamp formats")
    func formats() throws {
        let base = try #require(ISOTimestamp.parse("2024-05-03T10:21:44Z")).timeIntervalSince1970
        let millis = try #require(ISOTimestamp.parse("2024-05-03T10:21:44.123+0000")).timeIntervalSince1970
        #expect(abs(millis - base - 0.123) < 1e-6)
        #expect(ISOTimestamp.parse("2024-05-03T12:21:44+02:00")?.timeIntervalSince1970 == base)
        #expect(ISOTimestamp.parse("2024-05-03T12:21:44.000000+0200")?.timeIntervalSince1970 == base)
        #expect(ISOTimestamp.parse("2024-05-03T05:21:44-05")?.timeIntervalSince1970 == base)
        #expect(ISOTimestamp.parse("2024-05-03T12:21:44", timeZone: madrid)?.timeIntervalSince1970 == base)
        #expect(ISOTimestamp.parse("2024-05-03 10:21", timeZone: utc)?.timeIntervalSince1970 == base - 44)
        #expect(ISOTimestamp.parse("2024-05-03", timeZone: utc)?.timeIntervalSince1970 == base - 10 * 3600 - 21 * 60 - 44)
        for bad in ["no-es-fecha", "", "2024-13-01T00:00:00Z", "2024-02-30", "2024-05-03T25:00:00Z", "2024-05-03T10:21:44+9"] {
            #expect(ISOTimestamp.parse(bad) == nil, "\(bad)")
        }
    }

    @Test("local date uses the injected time zone")
    func localDate() throws {
        let importer = EventImporter(timeZone: madrid)
        let event: JSONValue = [
            "id": 42, "timestamp": "2024-05-03T23:30:00.000+0000", "title": "Glovo", "subtitle": nil,
            "eventType": "card_successful_transaction", "amount": ["value": -9.5, "currency": "EUR"],
        ]
        let row = try #require(importer.transaction(from: event))
        #expect(row.id == "42")
        #expect(row.date.iso == "2024-05-04")
        #expect(EventImporter(timeZone: utc).transaction(from: event)?.date.iso == "2024-05-03")
    }

    @Test("calendar arithmetic")
    func calendar() throws {
        let day = try #require(CalendarDay(iso: "2024-02-28"))
        #expect(day.adding(days: 1).iso == "2024-02-29")
        #expect(day.adding(days: 2).iso == "2024-03-01")
        #expect(CalendarDay(iso: "1970-01-01")?.ordinal == 0)
        #expect(CalendarDay(ordinal: day.ordinal) == day)
        #expect(YearMonth(iso: "2023-02")?.numberOfDays == 28)
        #expect(YearMonth(iso: "2024-12")?.adding(months: 1).iso == "2025-01")
        #expect(YearMonth(iso: "2024-01")?.adding(months: -1).iso == "2023-12")
        #expect(CalendarDay(iso: "2024-2-01") == nil)
    }
}

@Suite("Money formatting")
struct MoneyTests {
    @Test("amounts")
    func amounts() {
        #expect(Money.format(1234.56) == "1.234,56 €")
        #expect(Money.format(-1234.56) == "\u{2212}1.234,56 €")
        #expect(Money.format(1_234_567.891) == "1.234.567,89 €")
        #expect(Money.format(0.5) == "0,50 €")
        #expect(Money.format(-0.001) == "0,00 €")
        #expect(Money.format(nil) == "—")
        #expect(Money.format(999) == "999,00 €")
    }

    @Test("signed amounts")
    func signed() {
        #expect(Money.formatSigned(12.3) == "+12,30 €")
        #expect(Money.formatSigned(-1234) == "\u{2212}1.234,00 €")
        #expect(Money.formatSigned(0.001) == "0,00 €")
    }

    @Test("percentages and labels")
    func percent() throws {
        #expect(Money.formatPercent(0.123) == "12,3 %")
        #expect(Money.formatPercent(-0.5) == "\u{2212}50,0 %")
        #expect(Money.formatPercent(0.05, signed: true) == "+5,0 %")
        #expect(Money.formatPercent(0) == "0,0 %")
        let today = try #require(CalendarDay(iso: "2026-10-14"))
        #expect(SpanishDate.dayLabel(today, today: today) == "Hoy")
        #expect(SpanishDate.dayLabel(today.adding(days: -1), today: today) == "Ayer")
        #expect(SpanishDate.dayLabel(today.adding(days: -1), today: today.adding(days: 365)) == "13 de octubre de 2026")
        #expect(SpanishDate.monthName(try #require(YearMonth(iso: "2026-10"))) == "octubre 2026")
        #expect(SpanishDate.shortDate(today) == "14 oct")
    }
}
