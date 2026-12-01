import Foundation

/// The practice history laid out as a calendar, GitHub-contributions style:
/// one column per week, one row per weekday, month labels over the columns
/// where each month begins.
///
/// The sidecar only reports days the learner actually practised, so a flat
/// list of those days hides *when* they happened — two rows sitting side by
/// side may be a day apart or a fortnight apart. Placing every day on a real
/// grid, gaps included, is what makes the rhythm legible: the weeks you kept
/// up, the weekends you skipped, the stretch you missed entirely.
public struct ActivityCalendar: Sendable, Equatable {
    /// One square on the grid: a real calendar day, practised or not.
    public struct Day: Sendable, Equatable, Identifiable {
        public let date: String       // YYYY-MM-DD
        public let attempts: Int
        public let passed: Int
        /// Which grid column this day sits in (0 = leftmost/oldest week).
        public let week: Int
        /// Which grid row: 0 = the first day of the week, 6 = the last.
        public let weekday: Int
        public var id: String { date }
        /// A day with no practice is still drawn — as an empty square.
        public var isPractised: Bool { attempts > 0 }
    }

    /// A month label and the column it starts over.
    public struct MonthLabel: Sendable, Equatable, Identifiable {
        public let title: String      // "Jul"
        public let week: Int
        public var id: String { "\(title)-\(week)" }
    }

    public let days: [Day]
    public let months: [MonthLabel]
    /// Total columns in the grid — the view sizes cells to fit this many.
    public let weekCount: Int
    /// Weekday row headings, in grid-row order, honouring the locale's first
    /// weekday (Sunday-first in the US, Monday-first in much of Europe).
    public let weekdaySymbols: [String]
    /// The busiest day in the range, so cells can be shaded relative to it.
    public let maxAttempts: Int

    public var isEmpty: Bool { days.isEmpty }
}

extension ActivityCalendar {
    /// Build the grid spanning every day from the first practice to the last,
    /// padded out to whole weeks so the columns line up.
    ///
    /// - Parameters:
    ///   - activity: the practised days, in any order; days the learner
    ///     skipped are filled in as empty squares.
    ///   - calendar: injectable so tests pin the locale's first weekday and
    ///     time zone instead of inheriting the machine's.
    public static func build(
        activity: [DayActivity],
        calendar: Calendar = .current
    ) -> ActivityCalendar {
        var calendar = calendar
        calendar.timeZone = TimeZone(identifier: "UTC") ?? calendar.timeZone

        // Parse and de-duplicate: a malformed date is dropped rather than
        // silently shifting every later column by one.
        var byDay: [Date: DayActivity] = [:]
        for day in activity {
            guard let date = parse(day.date, calendar: calendar) else { continue }
            byDay[date] = day
        }
        guard let first = byDay.keys.min(), let last = byDay.keys.max() else {
            return ActivityCalendar(
                days: [], months: [], weekCount: 0,
                weekdaySymbols: orderedWeekdaySymbols(calendar), maxAttempts: 1
            )
        }

        // Start on the week boundary containing the first day, so row 0 is
        // always the same weekday all the way across the grid.
        let start = startOfWeek(for: first, calendar: calendar)
        let end = endOfWeek(for: last, calendar: calendar)

        var days: [Day] = []
        var months: [MonthLabel] = []
        var seenMonths: Set<String> = []
        var cursor = start
        var index = 0
        while cursor <= end {
            let week = index / 7
            let weekday = index % 7
            let key = format(cursor, calendar: calendar)
            let match = byDay[cursor]
            days.append(Day(
                date: key,
                attempts: match?.attempts ?? 0,
                passed: match?.passed ?? 0,
                week: week,
                weekday: weekday
            ))

            // Label a month over the first column that contains any of its
            // days — the same rule GitHub uses, so labels never repeat.
            let monthKey = String(key.prefix(7))
            if !seenMonths.contains(monthKey) {
                seenMonths.insert(monthKey)
                months.append(MonthLabel(title: monthTitle(cursor, calendar: calendar), week: week))
            }

            guard let next = calendar.date(byAdding: .day, value: 1, to: cursor) else { break }
            cursor = next
            index += 1
        }

        return ActivityCalendar(
            days: days,
            months: months,
            weekCount: (days.count + 6) / 7,
            weekdaySymbols: orderedWeekdaySymbols(calendar),
            maxAttempts: max(1, days.map(\.attempts).max() ?? 1)
        )
    }

    // MARK: - Date plumbing

    private static func parse(_ text: String, calendar: Calendar) -> Date? {
        let parts = text.prefix(10).split(separator: "-")
        guard parts.count == 3,
              let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2])
        else { return nil }
        return calendar.date(from: DateComponents(year: year, month: month, day: day))
    }

    private static func format(_ date: Date, calendar: Calendar) -> String {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    private static func startOfWeek(for date: Date, calendar: Calendar) -> Date {
        let offset = weekdayOffset(for: date, calendar: calendar)
        return calendar.date(byAdding: .day, value: -offset, to: date) ?? date
    }

    private static func endOfWeek(for date: Date, calendar: Calendar) -> Date {
        let offset = weekdayOffset(for: date, calendar: calendar)
        return calendar.date(byAdding: .day, value: 6 - offset, to: date) ?? date
    }

    /// How far into its week a date sits: 0 for the locale's first weekday.
    private static func weekdayOffset(for date: Date, calendar: Calendar) -> Int {
        let weekday = calendar.component(.weekday, from: date)
        return (weekday - calendar.firstWeekday + 7) % 7
    }

    private static func orderedWeekdaySymbols(_ calendar: Calendar) -> [String] {
        let symbols = named(calendar).shortWeekdaySymbols  // always Sunday-first
        guard symbols.count == 7 else { return symbols }
        let start = calendar.firstWeekday - 1
        return (0..<7).map { symbols[(start + $0) % 7] }
    }

    private static func monthTitle(_ date: Date, calendar: Calendar) -> String {
        let month = calendar.component(.month, from: date)
        let symbols = named(calendar).shortMonthSymbols
        guard month >= 1, month <= symbols.count else { return "" }
        return symbols[month - 1]
    }

    /// A calendar built without a locale names its months `"M07"`. Only the
    /// display symbols need one, so borrow the current locale rather than
    /// force every caller to attach one.
    private static func named(_ calendar: Calendar) -> Calendar {
        guard calendar.locale == nil else { return calendar }
        var named = calendar
        named.locale = Locale.current
        return named
    }
}
