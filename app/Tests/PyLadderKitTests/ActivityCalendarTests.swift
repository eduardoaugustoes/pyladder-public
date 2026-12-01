import Foundation
import Testing
@testable import PyLadderKit

/// The flat activity strip hid *when* practice happened — two adjacent cells
/// could be a day or a fortnight apart. The calendar's whole job is to put
/// every day on a real grid, so these tests pin the thing that makes it
/// truthful: skipped days occupy space, and a day lands on its actual weekday.
@Suite("ActivityCalendar — the practice history on a real grid")
struct ActivityCalendarTests {

    /// Sunday-first, UTC — so the expected rows don't depend on the machine
    /// running the tests.
    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.firstWeekday = 1
        calendar.timeZone = TimeZone(identifier: "UTC")!
        calendar.locale = Locale(identifier: "en_US")
        return calendar
    }

    private func day(_ date: String, _ attempts: Int = 1, _ passed: Int = 1) -> DayActivity {
        DayActivity(date: date, attempts: attempts, passed: passed)
    }

    @Test("a skipped day still takes up a square")
    func skippedDaysOccupySpace() {
        // 2026-07-12 is a Sunday; 2026-07-15 a Wednesday. The two days between
        // them were not practised, and must still appear.
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-12", 37), day("2026-07-15", 14)],
            calendar: calendar
        )
        let dates = grid.days.map(\.date)
        #expect(dates == ["2026-07-12", "2026-07-13", "2026-07-14", "2026-07-15",
                          "2026-07-16", "2026-07-17", "2026-07-18"])
        #expect(grid.days.filter(\.isPractised).map(\.date) == ["2026-07-12", "2026-07-15"])
        #expect(grid.days[1].attempts == 0)
    }

    @Test("each day lands on its real weekday row")
    func daysLandOnTheirWeekday() {
        let grid = ActivityCalendar.build(activity: [day("2026-07-15")], calendar: calendar)
        let wednesday = grid.days.first { $0.date == "2026-07-15" }
        #expect(wednesday?.weekday == 3)  // Sun=0 … Wed=3
        #expect(wednesday?.week == 0)
    }

    @Test("the grid starts on a week boundary, before the first practice")
    func gridStartsOnWeekBoundary() {
        // 2026-07-15 is a Wednesday, so the week it belongs to opens on the 12th.
        let grid = ActivityCalendar.build(activity: [day("2026-07-15")], calendar: calendar)
        #expect(grid.days.first?.date == "2026-07-12")
        #expect(grid.days.first?.weekday == 0)
        #expect(grid.days.last?.date == "2026-07-18")
        #expect(grid.days.count == 7)
    }

    @Test("weeks advance by column, and the count covers every day")
    func weeksAdvanceByColumn() {
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-12"), day("2026-07-26")],
            calendar: calendar
        )
        #expect(grid.weekCount == 3)
        #expect(grid.days.count == 21)
        #expect(grid.days.first { $0.date == "2026-07-26" }?.week == 2)
    }

    @Test("a month is labelled once, over the column it first appears in")
    func monthsLabelledOnceEach() {
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-12"), day("2026-09-01")],
            calendar: calendar
        )
        #expect(grid.months.map(\.title) == ["Jul", "Aug", "Sep"])
        // August opens on a Saturday, inside the week that starts 2026-07-26.
        #expect(grid.months.map(\.week) == [0, 2, 7])
    }

    @Test("weekday headings follow the locale's first weekday")
    func weekdayHeadingsFollowLocale() {
        var monday = calendar
        monday.firstWeekday = 2
        let sundayFirst = ActivityCalendar.build(activity: [day("2026-07-15")], calendar: calendar)
        let mondayFirst = ActivityCalendar.build(activity: [day("2026-07-15")], calendar: monday)

        #expect(sundayFirst.weekdaySymbols.first == calendar.shortWeekdaySymbols[0])
        #expect(mondayFirst.weekdaySymbols.first == calendar.shortWeekdaySymbols[1])
        // Same Wednesday, one row higher when the week opens on Monday.
        #expect(sundayFirst.days.first { $0.date == "2026-07-15" }?.weekday == 3)
        #expect(mondayFirst.days.first { $0.date == "2026-07-15" }?.weekday == 2)
        #expect(mondayFirst.days.first?.date == "2026-07-13")
    }

    @Test("the busiest day sets the shading scale")
    func busiestDaySetsScale() {
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-12", 5), day("2026-07-14", 79)],
            calendar: calendar
        )
        #expect(grid.maxAttempts == 79)
    }

    @Test("no practice yet is an empty grid, not a crash")
    func emptyHistory() {
        let grid = ActivityCalendar.build(activity: [], calendar: calendar)
        #expect(grid.isEmpty)
        #expect(grid.weekCount == 0)
        #expect(grid.maxAttempts == 1)  // never divide by zero
        #expect(grid.weekdaySymbols.count == 7)
    }

    @Test("a malformed date is dropped, not allowed to shift every later column")
    func malformedDateDropped() {
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-12"), day("not-a-date"), day("2026-07-15")],
            calendar: calendar
        )
        #expect(grid.days.count == 7)
        #expect(grid.days.filter(\.isPractised).count == 2)
    }

    @Test("timestamps longer than a date still land on their day")
    func longTimestampsParse() {
        let grid = ActivityCalendar.build(
            activity: [day("2026-07-15T14:03:22Z", 9)], calendar: calendar
        )
        #expect(grid.days.first { $0.attempts == 9 }?.date == "2026-07-15")
    }
}
