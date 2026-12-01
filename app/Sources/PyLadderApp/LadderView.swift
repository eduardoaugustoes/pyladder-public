import PyLadderKit
import SwiftUI

/// The Ladder tab: the curriculum as a linear 1–N progress checklist. Every atom
/// in ladder order, grouped into tier bands (beginner → advanced), each rung
/// showing its mastery state (a coloured dot, same vocabulary as the constellation)
/// and the legible "review in N days / overdue" signal. The complement to
/// Progress → Map: where the constellation is the *map*, this is the *checklist* —
/// scan top-to-bottom to see exactly how far up you are and what's next.
///
/// Read-only: it reflects progress, it doesn't launch practice (the scheduler owns
/// what you drill next).
struct LadderView: View {
    let sidecar: any Sidecar

    @State private var rows: [LadderRow]?
    @State private var loadError: String?
    @State private var searchText = ""

    var body: some View {
        Group {
            if let rows {
                loaded(rows)
            } else if let loadError {
                Text(loadError).font(.caption).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ProgressView("Reading your ladder…").controlSize(.large)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task { await load() }
    }

    private func load() async {
        do {
            let loaded = try await sidecar.ladder(now: Date())
            await MainActor.run { self.rows = loaded }
        } catch {
            await MainActor.run { self.loadError = "Couldn't load the ladder: \(error)" }
        }
    }

    /// Reset an atom's FSRS state (undo a penalty from a since-fixed grader bug),
    /// then reload so the row reflects its fresh "new" status.
    private func reset(_ row: LadderRow) async {
        _ = try? await sidecar.resetAtom(atomID: row.atomID, now: Date())
        await load()
    }

    /// Remove the atom's last attempt and the review it caused. Called twice
    /// per undo: first with `apply: false` to fill the confirmation dialog,
    /// then with `apply: true` once the learner agrees. Reloads only after a
    /// real change, because a preview changes nothing.
    private func undo(_ row: LadderRow, apply: Bool) async throws -> UndoResult {
        let result = try await sidecar.undoLastAttempt(atomID: row.atomID, now: Date(), apply: apply)
        if apply { await load() }
        return result
    }

    /// Re-arm a concept's entry briefing so its screen is shown again. Distinct
    /// from `reset` above in what it costs: nothing. No FSRS state is touched,
    /// so re-reading a rewritten briefing never sets back the schedule.
    private func resetBriefing(_ row: LadderRow) async {
        guard let key = row.conceptKey else { return }
        _ = try? await sidecar.resetBriefing(conceptKey: key)
        await load()
    }

    // MARK: - Loaded

    /// Filter by A# (e.g. "A335", "335", "a13"), rule, or concept — so a specific
    /// atom in 300+ rungs is one query away instead of a long scroll.
    private func matches(_ row: LadderRow) -> Bool {
        let q = searchText.trimmingCharacters(in: .whitespaces).lowercased()
        if q.isEmpty { return true }
        let label = String(format: "a%03d", row.atomID)        // "a335"
        let digits = String(row.atomID)                         // "335"
        return label.contains(q)
            || digits.contains(q.drop { $0 == "a" })            // "335" or "a335"
            || row.rule.lowercased().contains(q)
            || row.concept.lowercased().contains(q)
            || (row.conceptKey?.lowercased().contains(q) ?? false)
    }

    private func loaded(_ rows: [LadderRow]) -> some View {
        let filtered = rows.filter(matches)
        return ScrollView {
            LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                summary(rows, showing: filtered.count)
                if filtered.isEmpty {
                    Text("No atom matches “\(searchText)”")
                        .font(.system(size: 13)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .center).padding(.top, 40)
                } else {
                    ForEach(tierBands(filtered), id: \.tier) { band in
                        Section {
                            ForEach(band.rows) { row in
                                LadderRowView(
                                    row: row,
                                    onReset: { await reset(row) },
                                    onResetBriefing: { await resetBriefing(row) },
                                    onUndo: { apply in try await undo(row, apply: apply) }
                                )
                            }
                        } header: {
                            TierHeader(tier: band.tier, cleared: band.cleared, total: band.rows.count)
                        }
                    }
                }
            }
            .padding(.horizontal, 24)
            .padding(.bottom, 28)
        }
    }

    @ViewBuilder
    private func summary(_ rows: [LadderRow], showing: Int) -> some View {
        let cleared = rows.filter { $0.state == .mastered }.count
        let filtering = !searchText.trimmingCharacters(in: .whitespaces).isEmpty
        VStack(spacing: 10) {
            HStack {
                Text("Ladder")
                    .font(.system(size: 20, weight: .heavy, design: .rounded))
                    .foregroundStyle(LadderPalette.title)
                Spacer()
                Text(filtering ? "\(showing) of \(rows.count)" : "\(cleared) / \(rows.count) mastered")
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                    .foregroundStyle(.secondary)
            }
            briefingCoverage(rows)
            LadderSearchField(text: $searchText)
        }
        .padding(.top, 20).padding(.bottom, 12)
    }

    /// Concept coverage across the whole ladder, stated once at the top: how many
    /// rungs have had their briefing, how many are still ahead, and how many
    /// belong to no concept at all. The last number is the curriculum's own gap,
    /// and it only gets closed if it is visible.
    @ViewBuilder
    private func briefingCoverage(_ rows: [LadderRow]) -> some View {
        let covered = rows.filter { $0.conceptKey != nil }
        let seen = Set(covered.filter(\.briefingSeen).compactMap(\.conceptKey))
        let pending = Set(covered.filter { !$0.briefingSeen }.compactMap(\.conceptKey))
        HStack(spacing: 12) {
            legend("graduationcap.fill", LadderPalette.briefingSeen,
                   "\(seen.count) concepts briefed")
            legend("graduationcap", LadderPalette.briefingPending,
                   "\(pending.count) ahead")
            legend("circle.dashed", LadderPalette.uncovered,
                   "\(rows.count - covered.count) atoms uncovered")
            Spacer()
        }
    }

    private func legend(_ symbol: String, _ tint: Color, _ text: String) -> some View {
        HStack(spacing: 4) {
            Image(systemName: symbol).font(.system(size: 9)).foregroundStyle(tint)
            Text(text).font(.system(size: 10, weight: .medium, design: .rounded))
                .foregroundStyle(.secondary)
        }
    }

    // MARK: - Tier banding

    private struct Band { let tier: String; let rows: [LadderRow]; let cleared: Int }

    /// Group rows into contiguous tier bands, preserving ladder order. The
    /// curriculum's tiers are already contiguous in ladder order, so a running
    /// group over the ordered rows reproduces the bands without a re-sort.
    private func tierBands(_ rows: [LadderRow]) -> [Band] {
        var bands: [Band] = []
        var current: [LadderRow] = []
        for row in rows {
            if let first = current.first, first.tier != row.tier {
                bands.append(makeBand(current))
                current = []
            }
            current.append(row)
        }
        if !current.isEmpty { bands.append(makeBand(current)) }
        return bands
    }

    private func makeBand(_ rows: [LadderRow]) -> Band {
        Band(tier: rows[0].tier,
             rows: rows,
             cleared: rows.filter { $0.state == .mastered }.count)
    }
}

// MARK: - Search field (⌘F focuses it; filters by A# / rule / concept)

private struct LadderSearchField: View {
    @Binding var text: String
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 12)).foregroundStyle(.secondary)
            TextField("Search A# · rule · concept", text: $text)
                .textFieldStyle(.plain)
                .font(.system(size: 13, design: .monospaced))
                .focused($focused)
                .onSubmit { }
            if !text.isEmpty {
                Button { text = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.white.opacity(0.08), lineWidth: 1))
        .background(
            // ⌘F focuses the field — keyboard-first, matching the app's language.
            Button("") { focused = true }
                .keyboardShortcut("f", modifiers: .command)
                .hidden()
        )
    }
}

// MARK: - Tier header (pinned section header)

private struct TierHeader: View {
    let tier: String
    let cleared: Int
    let total: Int

    var body: some View {
        HStack(spacing: 10) {
            Text(tier.uppercased())
                .font(.system(size: 11, weight: .heavy, design: .rounded))
                .tracking(1.2)
                .foregroundStyle(LadderPalette.title)
            Text("\(cleared)/\(total)")
                .font(.system(size: 10, weight: .semibold, design: .rounded))
                .foregroundStyle(.secondary)
            Spacer()
        }
        .padding(.vertical, 8)
        .padding(.horizontal, 4)
        .background(LadderPalette.headerBackground)
    }
}

// MARK: - One rung

private struct LadderRowView: View {
    let row: LadderRow
    let onReset: () async -> Void
    let onResetBriefing: () async -> Void
    /// `apply: false` previews, `apply: true` writes. See `LadderView.undo`.
    let onUndo: (_ apply: Bool) async throws -> UndoResult

    @State private var confirmingReset = false
    /// The preview behind the undo dialog; the dialog is up while this is set.
    @State private var pendingUndo: UndoResult?
    /// Why an undo was refused, e.g. an atom with no attempt.
    @State private var undoRefusal: String?
    @State private var confirmingBriefingReset = false
    @State private var hovering = false

    /// The stable atom handle (e.g. A011) — matches the curriculum id and the
    /// `A###` label shown on the Practice card, so the ladder position (the left
    /// number) is never confused with the atom's identity.
    private var atomLabel: String { String(format: "A%03d", row.atomID) }

    var body: some View {
        HStack(spacing: 14) {
            Text("\(row.ladderOrder)")
                .font(.system(size: 12, weight: .bold, design: .monospaced))
                .foregroundStyle(.secondary)
                .frame(width: 30, alignment: .trailing)

            Circle()
                .fill(LadderPalette.color(for: row.state))
                .frame(width: 10, height: 10)

            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 7) {
                    Text(atomLabel)
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background(Color.white.opacity(0.06), in: Capsule())
                    Text(row.rule)
                        .font(.system(size: 13, weight: .semibold, design: .monospaced))
                        .foregroundStyle(LadderPalette.title)
                }
                conceptLine
            }

            Spacer()

            // Reset icon: hidden at rest, revealed on hover (Linear/GitHub row-action
            // pattern) — discoverable without cluttering the calm ladder. Only for
            // atoms that have progress to reset.
            if hovering {
                if row.daysUntilDue != nil {
                    Button { confirmingReset = true } label: {
                        Image(systemName: "arrow.counterclockwise")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("Reset \(atomLabel) progress")
                    .transition(.opacity)
                }
                // Only offered where it would do something: a briefing that has
                // not fired needs no re-arming, and an uncovered atom has none.
                if row.conceptKey != nil, row.briefingSeen {
                    Button { confirmingBriefingReset = true } label: {
                        Image(systemName: "graduationcap.circle")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(.secondary)
                    }
                    .buttonStyle(.plain)
                    .help("Show this concept's briefing again")
                    .transition(.opacity)
                }
            }

            dueChip
        }
        .padding(.vertical, 9)
        .padding(.horizontal, 6)
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
        .overlay(alignment: .bottom) {
            Rectangle().fill(Color.white.opacity(0.05)).frame(height: 1)
        }
        .contextMenu {
            Button(role: .destructive) { confirmingReset = true } label: {
                Label("Reset progress (\(atomLabel))", systemImage: "arrow.counterclockwise")
            }
            Button { Task { await previewUndo() } } label: {
                Label("Undo last attempt (\(atomLabel))", systemImage: "arrow.uturn.backward")
            }
            if let key = row.conceptKey, row.briefingSeen {
                Button { confirmingBriefingReset = true } label: {
                    Label("Show briefing again (\(key))", systemImage: "graduationcap")
                }
            }
        }
        .confirmationDialog(
            "Reset \(atomLabel) \(row.rule)?",
            isPresented: $confirmingReset, titleVisibility: .visible
        ) {
            Button("Reset FSRS progress", role: .destructive) {
                Task { await onReset() }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Clears this atom's memory schedule back to 'new' so it climbs cleanly (useful after a grader-bug penalty). Your attempt history is kept and the reset is logged.")
        }
        .confirmationDialog(
            "Show the “\(row.conceptTitle ?? row.conceptKey ?? "")” briefing again?",
            isPresented: $confirmingBriefingReset, titleVisibility: .visible
        ) {
            Button("Show it again") { Task { await onResetBriefing() } }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The briefing screen fires once, before the concept's first atom. This re-arms it so the next atom of this concept shows it again — worth doing when the briefing has been rewritten. No progress is lost.")
        }
        .confirmationDialog(
            "Undo the last attempt on \(atomLabel) \(row.rule)?",
            isPresented: Binding(
                get: { pendingUndo != nil }, set: { if !$0 { pendingUndo = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingUndo
        ) { _ in
            Button("Undo attempt", role: .destructive) {
                Task {
                    do { _ = try await onUndo(true) } catch { undoRefusal = Self.reason(error) }
                    pendingUndo = nil
                }
            }
            Button("Cancel", role: .cancel) { pendingUndo = nil }
        } message: { preview in
            Text(preview.summary + " For a slip, like a misspelt name. The removed attempt is kept in a log.")
        }
        .alert(
            "Nothing to undo",
            isPresented: Binding(
                get: { undoRefusal != nil }, set: { if !$0 { undoRefusal = nil } }
            )
        ) {
            Button("OK", role: .cancel) { undoRefusal = nil }
        } message: {
            Text(undoRefusal ?? "")
        }
    }

    /// Ask the sidecar what an undo would do, without doing it, and open the
    /// dialog with the answer. A refusal (no attempt, or only attempts from
    /// before a reset) opens the alert instead.
    private func previewUndo() async {
        do {
            pendingUndo = try await onUndo(false)
        } catch {
            undoRefusal = Self.reason(error)
        }
    }

    /// The sidecar's own sentence when it refused, rather than an enum dump.
    private static func reason(_ error: Error) -> String {
        if case .sidecarRejected(_, let message) = error as? SidecarError { return message }
        return String(describing: error)
    }

    /// The subtitle: which concept briefing owns this rung, and whether its
    /// screen has been seen — or, for a third of the ladder, that none does.
    @ViewBuilder
    private var conceptLine: some View {
        HStack(spacing: 5) {
            if let title = row.conceptTitle {
                Image(systemName: row.briefingSeen
                      ? "graduationcap.fill" : "graduationcap")
                    .font(.system(size: 9))
                    .foregroundStyle(row.briefingSeen
                                     ? LadderPalette.briefingSeen
                                     : LadderPalette.briefingPending)
                Text(title)
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                if !row.briefingSeen {
                    Text("briefing pending")
                        .font(.system(size: 9, weight: .semibold, design: .rounded))
                        .foregroundStyle(LadderPalette.briefingPending)
                        .padding(.horizontal, 4).padding(.vertical, 1)
                        .background(LadderPalette.briefingPending.opacity(0.14), in: Capsule())
                }
            } else {
                // Said plainly rather than left blank: 112 of 371 atoms belong to
                // no concept, and a silent row reads as "covered" when it is not.
                Text("\(row.concept) · no concept")
                    .font(.system(size: 11))
                    .foregroundStyle(LadderPalette.uncovered)
            }
        }
    }

    /// The state's legible caption on the right: for a reviewed atom, the
    /// review-timing signal; otherwise the state word itself (locked/available).
    @ViewBuilder
    private var dueChip: some View {
        if let days = row.daysUntilDue {
            let rounded = Int(days.rounded())
            let (text, tint): (String, Color) = {
                if rounded > 0 { return ("review \(rounded)d", LadderPalette.color(for: row.state)) }
                if rounded == 0 { return ("due today", LadderPalette.decay) }
                return ("overdue \(-rounded)d", LadderPalette.decay)
            }()
            Text(text)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(tint)
        } else {
            Text(row.state == .locked ? "locked" : "new")
                .font(.system(size: 11, weight: .medium, design: .rounded))
                .foregroundStyle(.secondary)
        }
    }
}

// MARK: - Palette (mirrors the constellation's state→colour vocabulary)

private enum LadderPalette {
    static let title = Color.white.opacity(0.92)
    static let decay = Color(red: 0.9, green: 0.45, blue: 0.45)
    /// A briefing already shown — the state a reset acts on.
    static let briefingSeen = Color(red: 0.45, green: 0.62, blue: 0.9)
    /// Carries a briefing not yet fired: it is still ahead of you.
    static let briefingPending = Color(red: 0.55, green: 0.78, blue: 0.55)
    /// No concept owns this atom. Dim, not alarming — it is a curriculum gap,
    /// not a mistake by the learner.
    static let uncovered = Color.white.opacity(0.32)

    static let headerBackground = Color(red: 0.04, green: 0.05, blue: 0.09).opacity(0.96)

    /// Same state→colour mapping the constellation uses, so a rung's dot and its
    /// star read identically across the two views.
    static func color(for state: ConstellationNode.State) -> Color {
        switch state {
        case .locked: return Color.white.opacity(0.18)
        case .available: return Color(red: 0.45, green: 0.55, blue: 0.75)
        case .inProgress: return Color(red: 0.95, green: 0.7, blue: 0.3)
        case .learning: return Color(red: 0.4, green: 0.8, blue: 0.55)
        case .mastered: return Color(red: 0.3, green: 0.95, blue: 0.6)
        case .decaying: return Color(red: 0.9, green: 0.45, blue: 0.45)
        }
    }
}
