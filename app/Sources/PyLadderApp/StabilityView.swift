import Charts
import PyLadderKit
import SwiftUI

/// Memory strength made legible — the answer to *"why has 'mastered' been stuck
/// for weeks?"*
///
/// Mastery is a threshold on FSRS stability, and a threshold makes a step
/// function: a learner can review diligently while a whole cohort climbs from 12
/// to 20 days, and the headline count never moves. The honest reading is "about
/// to break"; a bare number reads "stalled".
///
/// The screen answers that in the order the question is actually asked — *what do
/// I have* (cohort bands) → *why is it stuck* (histogram against the line) →
/// *when does it move* (projection) — then offers the drill-downs. Every number
/// is computed by the sidecar; this view derives none of them, so it can never
/// disagree with the mastered count in the header above it.
struct StabilityScreen: View {
    let sidecar: any Sidecar

    @State private var view: StabilityView?
    @State private var loadError: String?
    // A set, not a single value: with the whole curriculum in one section,
    // comparing two topics side by side is the common case.
    @State private var expandedCategories: Set<String> = []

    var body: some View {
        Group {
            if let view {
                if view.reviewed == 0 { empty } else { loaded(view) }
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

    private var empty: some View {
        VStack(spacing: 8) {
            Text("No memory yet").font(.system(size: 17, weight: .semibold, design: .rounded))
            Text("Grade a few atoms and your stability curve appears here.")
                .font(.system(size: 12)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func loaded(_ v: StabilityView) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 26) {
                cohortBands(v)
                histogram(v)
                projection(v)
                categories(v)
            }
            .padding(22)
        }
    }

    // MARK: - 1 · Cohort bands — "what do I have"

    private func cohortBands(_ v: StabilityView) -> some View {
        let c = v.cohorts
        return VStack(alignment: .leading, spacing: 10) {
            SectionTitle("Where your \(v.reviewed) reviewed atoms stand")
            HStack(spacing: 12) {
                CohortTile(count: c.mastered, label: "mastered", tint: StabilityPalette.mastered)
                CohortTile(count: c.almost, label: "almost", tint: StabilityPalette.almost)
                CohortTile(count: c.building, label: "building", tint: StabilityPalette.building)
                CohortTile(count: c.fresh, label: "fresh", tint: StabilityPalette.fresh)
            }
            if c.almost > 0 {
                // The sentence that dissolves the confusion: the counter is not
                // stalled, it is dammed.
                Text("\(c.almost) atoms are within one successful review of mastery.")
                    .font(.system(size: 12)).foregroundStyle(StabilityPalette.almost)
            }
        }
    }

    // MARK: - 2 · Histogram — "why is it stuck"

    private func histogram(_ v: StabilityView) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionTitle("Stability distribution")
            HStack(spacing: 12) {
                Text("Each bar is a two-day band.")
                    .font(.system(size: 11)).foregroundStyle(.secondary)
                LegendSwatch(tint: StabilityPalette.almost, label: "not yet mastered")
                LegendSwatch(tint: StabilityPalette.mastered, label: "past 21 days")
            }
            Chart {
                ForEach(v.histogram) { bucket in
                    // Plotted as a RANGE, not a point. A BarMark centres on its
                    // x-value, so plotting at `startDay` drew every bar half a
                    // band to the left — putting the 21-23 bucket astride the
                    // mastery line, the exact overlap the server-side bucket
                    // anchoring exists to prevent. Bars now span the band they
                    // actually represent.
                    BarMark(
                        xStart: .value("From", max(bucket.startDay, 0)),
                        xEnd: .value("To", bucket.endDay),
                        y: .value("Atoms", bucket.count)
                    )
                    .foregroundStyle(bucket.mastered
                        ? StabilityPalette.mastered : StabilityPalette.almost)
                    .opacity(bucket.count == 0 ? 0.12 : 1)
                }
                RuleMark(x: .value("Mastery", Self.masteryThresholdDays))
                    .lineStyle(StrokeStyle(lineWidth: 1.5, dash: [4, 3]))
                    .foregroundStyle(StabilityPalette.line)
                    .annotation(position: .top, alignment: .leading) {
                        Text("21d").font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(StabilityPalette.line)
                    }
            }
            .chartXAxis {
                AxisMarks(values: [0, 5, 10, 15, 21, 25, 30]) { value in
                    AxisGridLine()
                    AxisValueLabel { Text("\(value.as(Int.self) ?? 0)d").font(.system(size: 10)) }
                }
            }
            .chartYAxis { AxisMarks { _ in AxisGridLine(); AxisValueLabel() } }
            .frame(height: 170)
        }
    }

    // MARK: - 3 · Projection — "when does it move"

    private func projection(_ v: StabilityView) -> some View {
        let peak = v.projection.last?.mastered ?? 0
        let today = v.cohorts.mastered
        let earliest = v.history.first?.dayOffset ?? 0
        return VStack(alignment: .leading, spacing: 6) {
            SectionTitle("Mastered over time")
            // The past is what makes the forecast credible: a projection drawn
            // from nothing is a claim, but the same curve continuing a line the
            // learner recognises is a reading. The future half stays explicitly
            // conditional — a skipped week invalidates it.
            Text(peak > today
                 ? "Solid is what happened. Dashed is where you land if you keep up with reviews — \(today) → \(peak)."
                 : "Solid is what happened. No atoms are close enough to the line to cross this month.")
                .font(.system(size: 11)).foregroundStyle(.secondary)
            Chart {
                // The PAST carries the heavier fill. It is the earned, factual
                // half; the forecast is conditional, so weighting it more would
                // sell a projection over a record.
                ForEach(v.history) { point in
                    AreaMark(
                        x: .value("Day", point.dayOffset),
                        y: .value("Mastered", point.mastered)
                    )
                    .foregroundStyle(StabilityPalette.mastered.opacity(0.30))
                    LineMark(
                        x: .value("Day", point.dayOffset),
                        y: .value("Mastered", point.mastered),
                        series: .value("Series", "past")
                    )
                    .foregroundStyle(StabilityPalette.mastered)
                    .lineStyle(StrokeStyle(lineWidth: 2.5))
                    .interpolationMethod(.monotone)
                }
                ForEach(v.projection) { point in
                    LineMark(
                        x: .value("Day", point.dayOffset),
                        y: .value("Mastered", point.mastered),
                        series: .value("Series", "future")
                    )
                    .foregroundStyle(StabilityPalette.mastered.opacity(0.7))
                    .lineStyle(StrokeStyle(lineWidth: 2, dash: [5, 4]))
                    .interpolationMethod(.monotone)
                }
                RuleMark(x: .value("Today", 0))
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [2, 3]))
                    .foregroundStyle(StabilityPalette.line.opacity(0.7))
                    .annotation(position: .top, alignment: .center) {
                        Text("today").font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(StabilityPalette.line)
                    }
            }
            .chartXAxis {
                AxisMarks(values: Self.axisDays(from: earliest)) { value in
                    AxisGridLine()
                    AxisValueLabel {
                        Text(Self.dayLabel(value.as(Int.self) ?? 0))
                            .font(.system(size: 10))
                    }
                }
            }
            .frame(height: 170)
        }
    }

    /// Tick days spanning the replayed past through the forecast, always
    /// including 0 so "today" is anchored where the two halves meet.
    private static func axisDays(from earliest: Int) -> [Int] {
        let past = stride(from: 0, to: earliest - 1, by: -7).map { $0 }
        return (past + [0, 7, 14, 21, 28]).sorted()
    }

    private static func dayLabel(_ day: Int) -> String {
        if day == 0 { return "today" }
        return day < 0 ? "\(day)d" : "+\(day)d"
    }

    // MARK: - 4 · Categories

    private func categories(_ v: StabilityView) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionTitle("By topic")
                .accessibilityLabel("Every atom, by topic")
            let grouped = Dictionary(grouping: v.atoms, by: \.category)
            ForEach(v.categories) { cell in
                // Reviewed atoms first, strongest memory at the top, then the
                // not-yet-started ones in ladder order — so a topic reads as
                // "what I know" followed by "what is coming".
                let rows = (grouped[cell.category] ?? []).sorted {
                    $0.reviewed != $1.reviewed ? $0.reviewed
                        : ($0.reviewed ? $0.stability > $1.stability : $0.atomID < $1.atomID)
                }
                DisclosureGroup(
                    isExpanded: Binding(
                        get: { expandedCategories.contains(cell.category) },
                        set: { open in
                            if open { expandedCategories.insert(cell.category) }
                            else { expandedCategories.remove(cell.category) }
                        }
                    )
                ) {
                    VStack(spacing: 4) {
                        ForEach(rows) { AtomStabilityRow(row: $0) }
                    }
                    .padding(.top, 4)
                } label: {
                    HStack(spacing: 10) {
                        Text(cell.category)
                            .font(.system(size: 12))
                            .frame(width: 175, alignment: .leading)
                            .lineLimit(1)
                        // Three nested fills over one track: the track is the
                        // whole topic, the dim fill what has been seen, the
                        // bright fill what is mastered. Nesting (rather than
                        // stacking) makes `mastered ⊆ seen ⊆ total` readable.
                        GeometryReader { geo in
                            let width = geo.size.width
                            let denominator = CGFloat(max(cell.total, 1))
                            ZStack(alignment: .leading) {
                                Capsule().fill(Color.white.opacity(0.07))
                                Capsule().fill(StabilityPalette.mastered.opacity(0.32))
                                    .frame(width: width * CGFloat(cell.reviewed) / denominator)
                                Capsule().fill(StabilityPalette.mastered)
                                    .frame(width: width * CGFloat(cell.mastered) / denominator)
                            }
                        }
                        .frame(height: 8)
                        Text("\(cell.mastered)·\(cell.reviewed)·\(cell.total)")
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(.secondary)
                            .frame(width: 76, alignment: .trailing)
                    }
                }
            }
            // The three counts are nested, not independent, so the legend names
            // them in the order the eye reads the bar: brightest fill first.
            Text("mastered · seen · total — the full bar is every atom in the topic. Open a topic for its atoms; per-atom bars are log-scaled.")
                .font(.system(size: 10)).foregroundStyle(.secondary)
        }
    }

    // MARK: - 5 · Per-atom rows
    //
    // Folded into `categories` above: the topic bar IS the disclosure header, so
    // a topic's summary and its atoms are one thing rather than two sections
    // that had to be read against each other.

    // MARK: - Loading

    /// Mirrors `MATURE_STABILITY_DAYS` in the sidecar. Used only to place the rule
    /// line; every mastery *decision* is made server-side and arrives on the model.
    private static let masteryThresholdDays = 21

    private func load() async {
        do {
            view = try await sidecar.stability(now: Date())
        } catch {
            loadError = "Could not read stability: \(error)"
        }
    }
}

// MARK: - Components

private struct SectionTitle: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.system(size: 14, weight: .semibold, design: .rounded))
    }
}

private struct LegendSwatch: View {
    let tint: Color
    let label: String
    var body: some View {
        HStack(spacing: 4) {
            RoundedRectangle(cornerRadius: 2).fill(tint).frame(width: 9, height: 9)
            Text(label).font(.system(size: 11)).foregroundStyle(.secondary)
        }
    }
}

private struct CohortTile: View {
    let count: Int
    let label: String
    let tint: Color
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("\(count)").font(.system(size: 24, weight: .bold, design: .rounded))
                .foregroundStyle(tint)
            Text(label).font(.system(size: 11)).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 10).padding(.horizontal, 12)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.white.opacity(0.05)))
    }
}

private struct AtomStabilityRow: View {
    let row: StabilityAtomRow
    var body: some View {
        HStack(spacing: 10) {
            Text("A\(row.atomID)")
                .font(.system(size: 10, design: .monospaced))
                .foregroundStyle(.secondary).frame(width: 42, alignment: .leading)
            Text(row.rule).font(.system(size: 11)).lineLimit(1)
                .frame(width: 175, alignment: .leading)
                .foregroundStyle(row.reviewed ? .primary : .secondary)
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.white.opacity(0.07))
                    // An unreviewed atom draws no fill at all: zero stability is
                    // the absence of a measurement, not a measurement of zero.
                    if row.reviewed {
                        Capsule()
                            .fill(row.mastered ? StabilityPalette.mastered : StabilityPalette.almost)
                            .frame(width: geo.size.width * CGFloat(row.progress))
                    }
                }
            }
            .frame(height: 7)
            Text(row.reviewed ? String(format: "%.1fd", row.stability) : "—")
                .font(.system(size: 10, design: .monospaced))
                .foregroundStyle(row.mastered ? StabilityPalette.mastered : .secondary)
                .frame(width: 46, alignment: .trailing)
        }
    }
}

private enum StabilityPalette {
    static let mastered = Color(red: 0.25, green: 0.75, blue: 0.95)
    static let almost = Color(red: 0.4, green: 0.8, blue: 0.55)
    static let building = Color(red: 0.95, green: 0.7, blue: 0.3)
    static let fresh = Color.white.opacity(0.35)
    static let line = Color(red: 0.95, green: 0.55, blue: 0.35)
}
