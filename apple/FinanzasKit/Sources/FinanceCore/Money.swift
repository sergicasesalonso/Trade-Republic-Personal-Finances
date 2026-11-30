import Foundation

/// Number formats of the app (es_ES), matching `finanzas/ui/fmt.py`.
///
/// Grouping always uses `.` (also for 4-digit amounts, unlike CLDR's es_ES),
/// the decimal separator is `,` and negatives use the typographic minus U+2212.
public enum Money {
    public static let minusSign = "\u{2212}"
    /// Shown for missing values.
    public static let placeholder = "—"

    /// `1.234,56 €`, `−12,30 €`. `nil` and NaN give `—`.
    public static func format(_ value: Double?, currencySymbol: String = "€") -> String {
        guard let value, value.isFinite else { return placeholder }
        let digits = number(abs(value))
        let minus = value < 0 && !isZero(digits) ? minusSign : ""
        return "\(minus)\(digits) \(currencySymbol)"
    }

    /// Explicit sign: `+12,30 €`, `−12,30 €`, and `0,00 €` for zero.
    public static func formatSigned(_ value: Double?, currencySymbol: String = "€") -> String {
        guard let value, value.isFinite else { return placeholder }
        let digits = number(abs(value))
        if isZero(digits) { return "\(number(0)) \(currencySymbol)" }
        return "\(value > 0 ? "+" : minusSign)\(digits) \(currencySymbol)"
    }

    /// A fraction as a percentage: `0.123` → `12,3 %`. With `signed`, positives get `+`.
    public static func formatPercent(_ fraction: Double?, decimals: Int = 1, signed: Bool = false) -> String {
        guard let fraction, fraction.isFinite else { return placeholder }
        let digits = number(abs(fraction) * 100, decimals: decimals)
        if isZero(digits) { return "\(digits) %" }
        if fraction < 0 { return "\(minusSign)\(digits) %" }
        return signed ? "+\(digits) %" : "\(digits) %"
    }

    /// `1234.5` → `1.234,50` (no sign handling; pass absolute values).
    public static func number(_ value: Double, decimals: Int = 2) -> String {
        let plain = String(format: "%.\(max(decimals, 0))f", value)
        let negative = plain.hasPrefix("-")
        let unsigned = negative ? String(plain.dropFirst()) : plain
        let parts = unsigned.split(separator: ".", maxSplits: 1, omittingEmptySubsequences: false)
        let integer = Array(parts[0])
        var grouped = ""
        for (index, digit) in integer.enumerated() {
            if index > 0, (integer.count - index) % 3 == 0 { grouped.append(".") }
            grouped.append(digit)
        }
        let fraction = parts.count > 1 ? "," + parts[1] : ""
        return (negative ? "-" : "") + grouped + fraction
    }

    private static func isZero(_ digits: String) -> Bool {
        digits.allSatisfy { $0 == "0" || $0 == "." || $0 == "," }
    }
}

/// Spanish date labels, matching `finanzas/ui/fmt.py`.
public enum SpanishDate {
    public static let monthNames = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
        "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]

    /// `octubre 2026` (or `octubre` without the year).
    public static func monthName(_ month: YearMonth, includeYear: Bool = true) -> String {
        let name = monthNames[month.month - 1]
        return includeYear ? "\(name) \(month.year)" : name
    }

    /// `Hoy`, `Ayer`, `13 de octubre` (with the year when it is not the current one).
    public static func dayLabel(_ day: CalendarDay, today: CalendarDay) -> String {
        if day == today { return "Hoy" }
        if day.days(to: today) == 1 { return "Ayer" }
        let label = "\(day.day) de \(monthNames[day.month - 1])"
        return day.year == today.year ? label : "\(label) de \(day.year)"
    }

    /// `13 oct`.
    public static func shortDate(_ day: CalendarDay) -> String {
        "\(day.day) \(monthNames[day.month - 1].prefix(3))"
    }
}
