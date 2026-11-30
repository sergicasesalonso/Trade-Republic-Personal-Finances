import Foundation

/// A calendar date without time or time zone (`yyyy-MM-dd`), proleptic Gregorian.
public struct CalendarDay: Sendable, Hashable, Comparable, CustomStringConvertible {
    public let year: Int
    public let month: Int
    public let day: Int

    public init?(year: Int, month: Int, day: Int) {
        guard (1...12).contains(month), day >= 1, day <= YearMonth.numberOfDays(year: year, month: month) else {
            return nil
        }
        self.year = year
        self.month = month
        self.day = day
    }

    /// Parses `yyyy-MM-dd`.
    public init?(iso: String) {
        let parts = iso.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0].count == 4, parts[1].count == 2, parts[2].count == 2,
            let y = Int(parts[0]), let m = Int(parts[1]), let d = Int(parts[2])
        else { return nil }
        self.init(year: y, month: m, day: d)
    }

    /// The day `date` falls on in `timeZone`.
    public init(date: Date, timeZone: TimeZone = .current) {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        self.init(unchecked: parts.year ?? 1970, parts.month ?? 1, parts.day ?? 1)
    }

    init(unchecked year: Int, _ month: Int, _ day: Int) {
        self.year = year
        self.month = month
        self.day = day
    }

    /// Days since 1970-01-01.
    public var ordinal: Int {
        let y = month <= 2 ? year - 1 : year
        let era = (y >= 0 ? y : y - 399) / 400
        let yoe = y - era * 400
        let doy = (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 + day - 1
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146_097 + doe - 719_468
    }

    public init(ordinal: Int) {
        let z = ordinal + 719_468
        let era = (z >= 0 ? z : z - 146_096) / 146_097
        let doe = z - era * 146_097
        let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        let mp = (5 * doy + 2) / 153
        let d = doy - (153 * mp + 2) / 5 + 1
        let m = mp < 10 ? mp + 3 : mp - 9
        self.init(unchecked: yoe + era * 400 + (m <= 2 ? 1 : 0), m, d)
    }

    public func adding(days: Int) -> CalendarDay { CalendarDay(ordinal: ordinal + days) }

    /// Whole days from `self` to `other` (positive when `other` is later).
    public func days(to other: CalendarDay) -> Int { other.ordinal - ordinal }

    public var yearMonth: YearMonth { YearMonth(unchecked: year, month) }

    public var iso: String {
        String(format: "%04ld-%02ld-%02ld", year, month, day)
    }

    public var description: String { iso }

    public static func < (lhs: CalendarDay, rhs: CalendarDay) -> Bool {
        (lhs.year, lhs.month, lhs.day) < (rhs.year, rhs.month, rhs.day)
    }
}

/// A calendar month (`yyyy-MM`).
public struct YearMonth: Sendable, Hashable, Comparable, CustomStringConvertible {
    public let year: Int
    public let month: Int

    public init?(year: Int, month: Int) {
        guard (1...12).contains(month) else { return nil }
        self.year = year
        self.month = month
    }

    init(unchecked year: Int, _ month: Int) {
        self.year = year
        self.month = month
    }

    /// Parses `yyyy-MM`.
    public init?(iso: String) {
        let parts = iso.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.count == 2, parts[0].count == 4, parts[1].count == 2,
            let y = Int(parts[0]), let m = Int(parts[1])
        else { return nil }
        self.init(year: y, month: m)
    }

    public init(date: Date, timeZone: TimeZone = .current) {
        self = CalendarDay(date: date, timeZone: timeZone).yearMonth
    }

    public static func numberOfDays(year: Int, month: Int) -> Int {
        switch month {
        case 2:
            let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
            return leap ? 29 : 28
        case 4, 6, 9, 11: return 30
        default: return 31
        }
    }

    public var numberOfDays: Int { YearMonth.numberOfDays(year: year, month: month) }
    public var firstDay: CalendarDay { CalendarDay(unchecked: year, month, 1) }
    public var lastDay: CalendarDay { CalendarDay(unchecked: year, month, numberOfDays) }
    public var days: [CalendarDay] { (1...numberOfDays).map { CalendarDay(unchecked: year, month, $0) } }

    public func adding(months: Int) -> YearMonth {
        let index = year * 12 + (month - 1) + months
        let y = index >= 0 ? index / 12 : (index - 11) / 12
        return YearMonth(unchecked: y, index - y * 12 + 1)
    }

    public var iso: String { String(format: "%04ld-%02ld", year, month) }
    public var description: String { iso }

    public static func < (lhs: YearMonth, rhs: YearMonth) -> Bool {
        (lhs.year, lhs.month) < (rhs.year, rhs.month)
    }
}

/// Parses the ISO-8601 timestamps Trade Republic and pytr use:
/// `2024-05-03T10:21:44.123+0000`, `...Z`, `...+02:00` and naive `2024-06-01T12:00:00`.
public enum ISOTimestamp {
    /// Returns `nil` for anything Python's `datetime.fromisoformat` would reject.
    /// Naive timestamps are interpreted in `timeZone`.
    public static func parse(_ raw: String, timeZone: TimeZone = .current) -> Date? {
        let chars = Array(raw.trimmingCharacters(in: .whitespaces).utf8)
        guard chars.count >= 10, let day = parseDay(chars) else { return nil }

        var seconds = 0.0
        var offset: Int?
        if chars.count > 10 {
            guard chars[10] == UInt8(ascii: "T") || chars[10] == UInt8(ascii: " ") else { return nil }
            var rest = Array(chars[11...])
            (rest, offset) = splitOffset(rest) ?? ([], nil)
            guard !rest.isEmpty, let time = parseTime(rest) else { return nil }
            seconds = time
        }

        let local = Double(day.ordinal) * 86_400 + seconds
        if let offset {
            return Date(timeIntervalSince1970: local - Double(offset))
        }
        let guess = Date(timeIntervalSince1970: local - Double(timeZone.secondsFromGMT(for: Date(timeIntervalSince1970: local))))
        return Date(timeIntervalSince1970: local - Double(timeZone.secondsFromGMT(for: guess)))
    }

    private static func digits(_ bytes: ArraySlice<UInt8>) -> Int? {
        guard !bytes.isEmpty, bytes.allSatisfy({ $0 >= 48 && $0 <= 57 }) else { return nil }
        return bytes.reduce(0) { $0 * 10 + Int($1 - 48) }
    }

    private static func parseDay(_ c: [UInt8]) -> CalendarDay? {
        guard c[4] == UInt8(ascii: "-"), c[7] == UInt8(ascii: "-"),
            let y = digits(c[0..<4]), let m = digits(c[5..<7]), let d = digits(c[8..<10])
        else { return nil }
        return CalendarDay(year: y, month: m, day: d)
    }

    /// Splits a trailing `Z`, `±HH`, `±HHMM` or `±HH:MM` offset off the time part.
    private static func splitOffset(_ time: [UInt8]) -> ([UInt8], Int?)? {
        if time.last == UInt8(ascii: "Z") || time.last == UInt8(ascii: "z") {
            return (Array(time.dropLast()), 0)
        }
        guard let signIndex = time.lastIndex(where: { $0 == UInt8(ascii: "+") || $0 == UInt8(ascii: "-") }) else {
            return (time, nil)
        }
        let sign = time[signIndex] == UInt8(ascii: "-") ? -1 : 1
        let body = time[(signIndex + 1)...].filter { $0 != UInt8(ascii: ":") }
        guard body.count == 2 || body.count == 4 || body.count == 6,
            let hours = digits(body[body.startIndex..<body.startIndex + 2])
        else { return nil }
        let minutes = body.count >= 4 ? digits(body[body.startIndex + 2..<body.startIndex + 4]) : 0
        guard let minutes, hours < 24, minutes < 60 else { return nil }
        return (Array(time[..<signIndex]), sign * (hours * 3600 + minutes * 60))
    }

    /// `HH:MM`, `HH:MM:SS` or `HH:MM:SS.fff…` → seconds since midnight.
    private static func parseTime(_ t: [UInt8]) -> Double? {
        guard t.count >= 5, t[2] == UInt8(ascii: ":"), let h = digits(t[0..<2]), let m = digits(t[3..<5]),
            h < 24, m < 60
        else { return nil }
        var total = Double(h * 3600 + m * 60)
        guard t.count > 5 else { return total }
        guard t.count >= 8, t[5] == UInt8(ascii: ":"), let s = digits(t[6..<8]), s < 60 else { return nil }
        total += Double(s)
        guard t.count > 8 else { return total }
        guard t[8] == UInt8(ascii: ".") || t[8] == UInt8(ascii: ","), t.count > 9, digits(t[9...]) != nil else {
            return nil
        }
        let fraction = String(decoding: t[9...], as: UTF8.self)
        return total + (Double("0." + fraction) ?? 0)
    }
}
