import PyLadderKit
import SwiftUI

/// The review dashboard: the memory model made visible. Shows how much knowledge
/// is fading (due now), how durable it is (maturity buckets), the overall
/// retention, and the day-by-day practice activity — the Anki-style read on
/// "what should I shore up before climbing further?"
struct ReviewDashboardView: View {
    let sidecar: any Sidecar

    @State private var stats: ReviewStats?
    /// The streak's freeze detail, fetched alongside the review stats so the
    /// calendar can mark the days a freeze held. Optional and non-fatal: if it
    /// fails the heatmap simply draws no flames rather than refusing to load.
    @State private var frozenDays: Set<String> = []
    @State private var loadError: String?

    var body: some View {
        Group {
            if let stats {
                loaded(stats)
            } else if let loadError {
                Text(loadError).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ProgressView("Reading your memory…").controlSize(.large)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task { await load() }
    }

    private func loaded(_ s: ReviewStats) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                // Hero row: the numbers that drive "review before you climb".
                HStack(spacing: 16) {
                    StatTile(value: "\(s.dueNow)", label: "due for review",
                             tint: s.dueNow > 0 ? DashPalette.due : DashPalette.good,
                             emphasis: true)
                    StatTile(value: "\(Int((s.averageRetention * 100).rounded()))%",
                             label: "avg retention",
                             tint: s.averageRetention >= s.targetRetention
                                 ? DashPalette.good : DashPalette.due)
                    StatTile(value: "\(s.reviewed)/\(s.totalAtoms)", label: "atoms seen",
                             tint: DashPalette.neutral)
                    StatTile(value: "\(s.new)", label: "never touched",
                             tint: DashPalette.neutral)
                }

                MaturityBar(stats: s)
                ActivityHeatmap(activity: s.activity, frozenDays: frozenDays)

                Text("Review-first: PyLadder surfaces the atoms whose recall has "
                     + "decayed below \(Int(s.targetRetention * 100))% before any new material — "
                     + "consolidate what's fading, then climb.")
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .padding(.top, 4)
            }
            .padding(28)
        }
    }

    private func load() async {
        do {
            let s = try await sidecar.reviewStats(now: Date())
            // Best-effort: a missing streak read costs the flames, not the screen.
            let frozen = try? await sidecar.lifetimeStats(now: Date()).frozenDays
            await MainActor.run {
                self.stats = s
                self.frozenDays = Set(frozen ?? [])
            }
        } catch {
            await MainActor.run { self.loadError = "Couldn't load review stats: \(error)" }
        }
    }
}

// MARK: - Stat tile

private struct StatTile: View {
    let value: String
    let label: String
    let tint: Color
    var emphasis: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(value)
                .font(.system(size: emphasis ? 34 : 26, weight: .heavy, design: .rounded))
                .foregroundStyle(tint)
            Text(label)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14).fill(DashPalette.card))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(tint.opacity(0.25), lineWidth: 1))
    }
}

// MARK: - Maturity bar (new / learning / young / mature)

private struct MaturityBar: View {
    let stats: ReviewStats

    private var segments: [(label: String, count: Int, color: Color)] {
        [
            ("mature", stats.mature, DashPalette.mature),
            ("young", stats.young, DashPalette.young),
            ("learning", stats.learning, DashPalette.learning),
            ("new", stats.new, DashPalette.neutral),
        ]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Knowledge maturity")
                .font(.system(size: 14, weight: .bold, design: .rounded))
            GeometryReader { geo in
                HStack(spacing: 2) {
                    ForEach(segments, id: \.label) { seg in
                        if seg.count > 0 {
                            Rectangle().fill(seg.color)
                                .frame(width: max(2, geo.size.width * CGFloat(seg.count) / CGFloat(max(1, stats.totalAtoms))))
                        }
                    }
                }
                .clipShape(Capsule())
            }
            .frame(height: 20)
            HStack(spacing: 16) {
                ForEach(segments, id: \.label) { seg in
                    HStack(spacing: 5) {
                        Circle().fill(seg.color).frame(width: 9, height: 9)
                        Text("\(seg.count) \(seg.label)")
                            .font(.system(size: 11, weight: .medium, design: .rounded))
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14).fill(DashPalette.card))
    }
}

// MARK: - Activity calendar (GitHub-contributions grid)

/// Practice history as a calendar: weeks run left to right as columns,
/// weekdays top to bottom as rows, month names over the column each month
/// opens in. The flat strip it replaces listed only the days that had
/// practice, so a gap of one day and a gap of three weeks looked identical —
/// and finding a particular date meant reading every label. On the grid a
/// skipped day is a visible hole, and the shape of a habit reads at a glance.
private struct ActivityHeatmap: View {
    let activity: [DayActivity]
    /// ISO days (`YYYY-MM-DD`) the current streak bridged with a freeze. They are
    /// days with no practice, so they stay empty sockets — but an empty socket is
    /// exactly what a broken streak looks like too, and the learner cannot tell
    /// the two apart. The flame says which holes the streak survived.
    var frozenDays: Set<String> = []

    /// Cells shrink to fit every week on screen, so nothing scrolls, but stop
    /// at a floor that stays readable and a ceiling that keeps a short history
    /// from ballooning into giant squares. The ceiling is generous because a
    /// few months of practice should fill the card, not huddle in one corner.
    private static let minCell: CGFloat = 9
    private static let maxCell: CGFloat = 44
    private static let gutterWidth: CGFloat = 30

    private static let spacing: CGFloat = 3

    /// The card's measured width, which sets how large a cell can be.
    @State private var width: CGFloat = 0

    private var grid: ActivityCalendar { ActivityCalendar.build(activity: activity) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text("Practice activity")
                    .font(.system(size: 14, weight: .bold, design: .rounded))
                Spacer()
                if !grid.isEmpty { intensityLegend }
            }
            if grid.isEmpty {
                Text("No practice logged yet — start climbing.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                calendar(grid)
            }
        }
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14).fill(DashPalette.card))
    }

    /// The card's width decides the cell size, so the width is measured with a
    /// GeometryReader riding along as a *background* — a background takes its
    /// size from the content rather than imposing one, which lets the grid keep
    /// its own natural height instead of the card having to guess it.
    private func calendar(_ grid: ActivityCalendar) -> some View {
        body(grid, cell: cellSize(for: grid))
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .background {
                GeometryReader { geo in
                    Color.clear
                        .onAppear { width = geo.size.width }
                        .onChange(of: geo.size.width) { _, new in width = new }
                }
            }
    }

    private func cellSize(for grid: ActivityCalendar) -> CGFloat {
        guard grid.weekCount > 0, width > 0 else { return Self.maxCell }
        let available = width - Self.gutterWidth
        let raw = (available - Self.spacing * CGFloat(grid.weekCount - 1)) / CGFloat(grid.weekCount)
        return min(Self.maxCell, max(Self.minCell, raw))
    }

    private func body(_ grid: ActivityCalendar, cell: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            monthRow(grid, cell: cell, spacing: Self.spacing)
            HStack(alignment: .top, spacing: 0) {
                weekdayGutter(grid, cell: cell, spacing: Self.spacing)
                dayGrid(grid, cell: cell, spacing: Self.spacing)
            }
        }
    }

    /// Month names sit over the column their month begins in, positioned by
    /// offsetting from the previous label rather than absolutely — so the row
    /// stays in step with whatever cell width the grid settled on.
    private func monthRow(_ grid: ActivityCalendar, cell: CGFloat, spacing: CGFloat) -> some View {
        let step = cell + spacing
        return HStack(alignment: .bottom, spacing: 0) {
            ForEach(Array(grid.months.enumerated()), id: \.element.id) { index, month in
                let previous = index == 0 ? 0 : grid.months[index - 1].week
                Text(month.title)
                    .font(.system(size: 10, weight: .semibold, design: .rounded))
                    .foregroundStyle(.secondary)
                    .fixedSize()
                    .frame(width: 1, alignment: .leading)
                    .padding(.leading, CGFloat(month.week - previous) * step)
            }
            Spacer(minLength: 0)
        }
        .padding(.leading, Self.gutterWidth)
        .frame(height: 12)
    }

    /// Only alternate weekdays are labelled — seven stacked names at this cell
    /// size collide, and the pattern is still readable from three anchors.
    private func weekdayGutter(_ grid: ActivityCalendar, cell: CGFloat, spacing: CGFloat) -> some View {
        VStack(spacing: spacing) {
            ForEach(Array(grid.weekdaySymbols.enumerated()), id: \.offset) { row, symbol in
                Text(row % 2 == 1 ? symbol : "")
                    .font(.system(size: 9, design: .rounded))
                    .foregroundStyle(.secondary)
                    .frame(width: Self.gutterWidth - 4, height: cell, alignment: .leading)
            }
        }
        .frame(width: Self.gutterWidth, alignment: .leading)
    }

    private func dayGrid(_ grid: ActivityCalendar, cell: CGFloat, spacing: CGFloat) -> some View {
        let byRow = Dictionary(grouping: grid.days, by: \.weekday)
        return VStack(spacing: spacing) {
            ForEach(0..<7, id: \.self) { row in
                HStack(spacing: spacing) {
                    ForEach(byRow[row] ?? []) { day in
                        bucket(for: day, max: grid.maxAttempts, cell: cell)
                            .frame(width: cell, height: cell)
                            // The attempt count only fits once cells are big
                            // enough; below that the water line carries it alone.
                            .overlay {
                                if cell >= 22, day.isPractised {
                                    Text("\(day.attempts)")
                                        .font(.system(size: 11, weight: .bold, design: .rounded))
                                        .foregroundStyle(.white)
                                } else if isFrozen(day) {
                                    flame(cell: cell)
                                }
                            }
                            .help(tooltip(for: day))
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }

    /// Each day is a bucket filling with water. The level is how much of the
    /// day's practice was *passed*, so a half-filled square means half the
    /// attempts landed — the ratio the old ramp never showed. The water's
    /// shade still carries volume, on the same green ramp as before, so a
    /// heavy day reads darker than a light one at the same pass rate.
    ///
    /// Both channels are needed: level alone makes a single lucky attempt look
    /// identical to a flawless fifty, and shade alone hides whether a busy day
    /// went well. Days without practice hold no water and are drawn as empty
    /// sockets, which is what keeps the gaps visible.
    private func bucket(for day: ActivityCalendar.Day, max maxAttempts: Int, cell: CGFloat)
        -> some View
    {
        let shape = RoundedRectangle(cornerRadius: cell > 20 ? 4 : 2)
        return shape
            .fill(Color.white.opacity(0.06))
            .overlay(alignment: .bottom) {
                if day.isPractised {
                    shape
                        .fill(water(for: day, max: maxAttempts))
                        .frame(height: cell * fillFraction(for: day))
                }
            }
            // The fill is a full rounded rect cropped to the water's height, so
            // its bottom corners follow the socket's and its top edge cuts flat
            // across — a waterline, not a floating pill.
            .clipShape(shape)
    }

    /// How high the water sits: passed over attempted. A practised day always
    /// shows a sliver, so a day where nothing passed still reads as "you were
    /// here" rather than as a day you skipped.
    private func fillFraction(for day: ActivityCalendar.Day) -> CGFloat {
        guard day.attempts > 0 else { return 0 }
        let ratio = CGFloat(day.passed) / CGFloat(day.attempts)
        return max(0.08, min(1, ratio))
    }

    /// Volume, on the ramp the grid has always used: pale water is a light
    /// day, dark water a heavy one, measured against the busiest day on show.
    private func water(for day: ActivityCalendar.Day, max maxAttempts: Int) -> Color {
        DashPalette.good.opacity(0.3 + 0.6 * Double(day.attempts) / Double(maxAttempts))
    }

    /// A day the streak bridged: no practice happened, but a freeze paid for it.
    private func isFrozen(_ day: ActivityCalendar.Day) -> Bool {
        !day.isPractised && frozenDays.contains(day.date)
    }

    /// The mark on a bridged day — the same flame the streak chip uses, so the
    /// header's count and these dots read as one fact rather than two. It sits in
    /// an empty socket at a size that survives the smallest cells, where the
    /// attempt numbers have already been dropped.
    private func flame(cell: CGFloat) -> some View {
        Image(systemName: "flame.fill")
            .font(.system(size: max(7, min(13, cell * 0.42))))
            .foregroundStyle(DashPalette.learning)
    }

    private func tooltip(for day: ActivityCalendar.Day) -> String {
        if day.isPractised {
            return "\(day.date) — \(day.attempts) attempts, \(day.passed) passed"
        }
        return isFrozen(day)
            ? "\(day.date) — no practice; a streak freeze held the run"
            : "\(day.date) — no practice"
    }

    /// Two keys, because a cell now says two things. The first shows the water
    /// rising — the share of attempts passed. The second shows it darkening —
    /// how many attempts there were.
    private var intensityLegend: some View {
        HStack(spacing: 10) {
            legendKey(caption: "0%", trailing: "100% passed") { level in
                RoundedRectangle(cornerRadius: 2)
                    .fill(Color.white.opacity(0.06))
                    .frame(width: 9, height: 9)
                    .overlay(alignment: .bottom) {
                        RoundedRectangle(cornerRadius: 2)
                            .fill(DashPalette.good.opacity(0.6))
                            .frame(height: max(1, 9 * level))
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 2))
            }
            legendKey(caption: "less", trailing: "more") { level in
                RoundedRectangle(cornerRadius: 2)
                    .fill(DashPalette.good.opacity(0.3 + 0.6 * level))
                    .frame(width: 9, height: 9)
            }
        }
    }

    private func legendKey<Swatch: View>(
        caption: String, trailing: String,
        @ViewBuilder swatch: @escaping (Double) -> Swatch
    ) -> some View {
        HStack(spacing: 4) {
            Text(caption)
                .font(.system(size: 9, design: .rounded)).foregroundStyle(.secondary)
            ForEach([0.0, 0.25, 0.5, 0.75, 1.0], id: \.self) { level in
                swatch(level)
            }
            Text(trailing)
                .font(.system(size: 9, design: .rounded)).foregroundStyle(.secondary)
        }
    }
}

// MARK: - Palette

private enum DashPalette {
    static let card = Color.white.opacity(0.05)
    static let due = Color(red: 0.95, green: 0.55, blue: 0.35)
    static let good = Color(red: 0.3, green: 0.85, blue: 0.55)
    static let mature = Color(red: 0.25, green: 0.75, blue: 0.95)
    static let young = Color(red: 0.4, green: 0.8, blue: 0.55)
    static let learning = Color(red: 0.95, green: 0.7, blue: 0.3)
    static let neutral = Color.white.opacity(0.35)
}
