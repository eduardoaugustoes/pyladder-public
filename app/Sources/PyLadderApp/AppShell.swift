import SwiftUI
import PyLadderProject
import PyLadderKit
import PyLadderLanguages

/// The window's chrome and its router: background, sidebar, header, and the
/// decision about which screen the selected destination shows.
///
/// Extracted from `TypingSessionView`, which had grown to hold both the app's
/// navigation and one screen's entire drill logic. That worked while there was
/// one built screen; it stops working the moment a destination owns real state
/// of its own. A workspace needs an open project, a set of tabs, a running
/// process and a chosen interpreter — putting that beside the typing drill's
/// state would put business logic in a view, which this codebase deliberately
/// does not do (see `PyLadderApp.swift`).
///
/// So the split is: this type knows *where you are*, and each screen knows
/// *what it does*. Adding a destination means adding a case here and a screen
/// there — never editing a branch chain inside somebody else's view.
struct AppShell: View {
    let languages: LanguageSelection
    private var session: TypingSession { languages.session }
    @State private var selection: Destination = .practice
    private let requests = OpenFileRequests.shared

    /// Chrome hidden so the whole window is the work.
    ///
    /// Owned here because this is what draws the sidebar and header; the
    /// workspace toggles it and hides its own tree to match. Only Projects
    /// uses it — the trainer's screens have nothing to focus on.
    @State private var isFocusMode = false
    /// Which problem the APPLY session is on, chosen from the Problems lens.
    @State private var applyProblemID: String?
    /// The tag the learner drilled into from Decks, if any. Same pattern as
    /// `applyProblemID`: the lens that starts the work owns the selection, and
    /// the shell owns the navigation that follows it.
    @State private var recallTag: String?
    /// The last scored session. Set at submit, never during — see
    /// `ApplyResultsScreen` on why no score exists mid-session.
    @State private var applyVerdict: ApplyVerdict?
    /// The exercise workspace being worked in. Same pattern as
    /// `applyProblemID`: the lens that starts the work owns the selection, the
    /// shell owns the navigation that follows it. Holds the prepared workspace
    /// rather than an id, because preparing it is a copy — doing that again on
    /// every render would re-seed the folder under the learner.
    @State private var exercise: ExerciseWorkspace?

    var body: some View {
        ZStack {
            PyLadderBackground()
            HStack(spacing: 0) {
                if !isFocusMode {
                    Sidebar(selection: $selection, languages: languages)
                }
                VStack(spacing: 0) {
                    if !isFocusMode {
                        header
                        Divider().overlay(Color.white.opacity(0.06))
                    }
                    screen(for: selection)
                        // A screen keeps its `@State` across renders, so one
                        // built on another language's client would keep using
                        // it. Keying by language rebuilds it; Projects is not a
                        // language's and keeps its open project.
                        .id(selection == .projects ? "projects" : languages.current.id)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
        .onChange(of: selection) {
            // Leaving a workspace must not strand the window with no
            // navigation. Both workspaces use focus mode; every other screen
            // has nothing to focus on.
            if selection != .projects, selection != .exerciseWorkspace {
                isFocusMode = false
            }
        }
        .onChange(of: languages.current.id) {
            // Picks made in one language mean nothing in another.
            applyProblemID = nil
            applyVerdict = nil
            recallTag = nil
            exercise = nil
            if !languages.current.shows(section: selection.subject) {
                selection = Sidebar.firstShown(for: languages.current)
            }
        }
        .onChange(of: requests.pending.isEmpty, initial: true) {
            // A file arriving from Finder means the workspace, whatever screen was
            // up; the Projects screen drains the queue once it is on screen.
            if !requests.pending.isEmpty { selection = .projects }
        }
    }

    /// The screen for a destination. Every case is one line: a destination that
    /// needs setup earns its own view rather than growing a branch here.
    @ViewBuilder
    private func screen(for destination: Destination) -> some View {
        switch destination {
        case .practice:
            TypingSessionView(session: session, profile: languages.current.profile)
        case .progress:
            ProgressScreen(sidecar: session.connection)
        case .ladder:
            LadderView(sidecar: session.connection)
        case .typingPractice:
            PslView(sidecar: session.connection)
        case .typingProgress:
            PslProgressView(sidecar: session.connection)
        case .projects:
            ProjectsScreen(isFocusMode: $isFocusMode)
        case .exerciseProblems:
            ExerciseProblemsScreen(
                sidecar: session.connection,
                onPick: { opened in
                    exercise = opened
                    selection = .exerciseWorkspace
                }
            )
        case .exerciseWorkspace:
            // A workspace needs an exercise. Sending the learner to the picker
            // rather than opening an empty editor keeps the lens honest about
            // what it is for — the rule `.applySession` follows above.
            if let exercise {
                ExerciseWorkspaceScreen(
                    workspace: exercise,
                    isFocusMode: $isFocusMode,
                    // Clearing it is what frees the learner: the workspace lens
                    // falls back to the picker without one.
                    onLeave: {
                        self.exercise = nil
                        selection = .exerciseProblems
                    }
                )
                // Keyed by the workspace so switching exercises rebuilds the
                // screen rather than leaving the previous one's clock running —
                // a `@State` clock is constructed once per identity, not per body.
                .id(exercise.workspace)
            } else {
                ExerciseProblemsScreen(
                    sidecar: session.connection,
                    onPick: { opened in
                        exercise = opened
                        selection = .exerciseWorkspace
                    }
                )
            }
        case .applyProblems:
            ApplyProblemsScreen(
                sidecar: session.connection,
                startedProblemID: $applyProblemID,
                onPick: { selection = .applySession }
            )
        case .applySession:
            // A session needs a problem. Sending the learner to Problems rather
            // than opening an empty session keeps the lens honest about what it
            // is for.
            // Bind to a differently-named constant: `if let applyProblemID`
            // shadows the @State, so the leave closure below could not clear it.
            if let activeProblemID = applyProblemID {
                ApplySessionScreen(
                    sidecar: session.connection,
                    problemID: activeProblemID,
                    onFinished: { applyVerdict = $0 },
                    // Clearing the id is what actually frees the learner: the
                    // session lens falls back to the picker without it.
                    onLeave: {
                        applyProblemID = nil
                        selection = .applyProblems
                    }
                )
            } else {
                ApplyProblemsScreen(
                    sidecar: session.connection,
                    startedProblemID: $applyProblemID,
                    onPick: { selection = .applySession }
                )
            }
        case .applyResults:
            ApplyResultsScreen(verdict: applyVerdict, sidecar: session.connection)
        case .recallPractice:
            // Keyed by the tag so switching drills rebuilds the session rather
            // than leaving the previous tag's card on screen — a `@State`
            // session is constructed once per identity, not per body.
            RecallPracticeScreen(recallService: languages.recallRouter, tag: recallTag)
                .id(recallTag ?? "")
        case .recallDecks:
            RecallDecksScreen(
                recallService: languages.recallRouter,
                onDrill: { tag in
                    recallTag = tag
                    selection = .recallPractice
                }
            )
        case .recallProgress:
            RecallProgressScreen(recallService: languages.recallRouter)
        // Kept deliberately: `default:` still catches `typingLadder` and
        // `settings`, whose screens are genuinely unbuilt. Replacing it with
        // explicit cases would break the build.
        default:
            ComingSoon(destination: destination)
        }
    }

    /// Title and all-time meters — chrome, not a screen, so it stays put while
    /// the destination changes beneath it.
    private var header: some View {
        HStack(alignment: .center, spacing: 28) {
            VStack(alignment: .leading, spacing: 2) {
                Text("PyLadder")
                    .font(.system(size: 22, weight: .heavy, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                    .fixedSize()
                // The tagline is the one part of the header worth losing on a
                // narrow window, so it yields first — truncating here keeps
                // the meters whole instead of squeezing them.
                Text("zero to hero, one atom at a time")
                    .font(.system(size: 12, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
            .layoutPriority(-1)
            Spacer(minLength: 12)
            // ALL-TIME progress (streak / best WPM / mastered) from the durable
            // store — not the per-session counters, which reset every launch.
            // `session.attempted` still increments in memory on each submit, so
            // it works as the refresh trigger and the meters update live.
            AllTimeHeaderMeters(sidecar: session.connection, refreshOn: session.attempted)
                // A new identity per language reloads the meters from that
                // language's store instead of showing the last one's numbers.
                .id(languages.current.id)
        }
        .padding(.horizontal, 40)
        .padding(.vertical, 26)
    }
}

// MARK: - Header meters

private struct MeterChip: View {
    let icon: String
    let label: String
    let value: String
    let tint: Color

    /// Drop the caption when the window is too narrow to seat all three chips
    /// with their labels — the number and its icon still say which meter it is.
    var showsLabel: Bool = true

    /// Small marks set beside the value — `held` of them lit, the rest dimmed.
    ///
    /// The streak's freeze count went in the caption first and stretched the chip
    /// to nearly twice its siblings' width, which broke the three-chip set: a
    /// caption slot sized for "best wpm" cannot also carry a sentence. As pips the
    /// count is countable at a glance, costs a fixed few points of width whatever
    /// the numbers are, and keeps the caption free to name the meter.
    var pips: (held: Int, total: Int)?

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: icon).font(.system(size: 13, weight: .bold)).foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 6) {
                    Text(value)
                        .font(.system(size: 16, weight: .heavy, design: .rounded))
                        .foregroundStyle(PyLadderPalette.title)
                        .contentTransition(.numericText())
                        .animation(.snappy, value: value)
                    if let pips, pips.total > 0 { pipRow(pips) }
                }
                if showsLabel {
                    Text(label)
                        .font(.system(size: 9, weight: .bold, design: .rounded))
                        .tracking(0.8)
                        .foregroundStyle(PyLadderPalette.subtle)
                }
            }
            // Without this the header's HStack compresses a chip below its
            // intrinsic width and the caption wraps one letter per line.
            .fixedSize(horizontal: true, vertical: false)
        }
        .padding(.horizontal, showsLabel ? 18 : 14).padding(.vertical, 12)
        .background(Capsule().fill(PyLadderPalette.card))
        .overlay(Capsule().strokeBorder(tint.opacity(0.22), lineWidth: 1))
        .fixedSize()
    }

    /// One dot per earned freeze: lit for the ones still in hand, dimmed for the
    /// ones this run has already spent. A dimmed dot is deliberately still drawn —
    /// "you have two of three" and "you have two" are different facts, and only
    /// the first says the streak is currently leaning on one.
    ///
    /// Dots rather than small flames: the chip already leads with a flame, and a
    /// row of three more beside the number reads as one continuous run of four
    /// glyphs, so the icon gets miscounted into the total. A neutral shape keeps
    /// the leading flame as the meter's identity and the dots as its quantity.
    private func pipRow(_ pips: (held: Int, total: Int)) -> some View {
        HStack(spacing: 2) {
            ForEach(0..<pips.total, id: \.self) { index in
                Circle()
                    .fill(tint.opacity(index < pips.held ? 0.95 : 0.20))
                    .frame(width: 5, height: 5)
            }
        }
        .help("\(pips.held) of \(pips.total) streak freezes left — "
              + "days you can skip without breaking the run")
    }
}

/// The all-time header meters — streak, best WPM, mastered — loaded from the
/// durable store so they reflect real cross-day progress, not the current launch.
/// Reloads whenever `refreshOn` changes (the session's attempt counter), so a
/// fresh pass updates them immediately. Falls back to em-dashes before the first
/// load resolves, never blocking the header.
private struct AllTimeHeaderMeters: View {
    let sidecar: any Sidecar
    let refreshOn: Int

    @State private var stats: LifetimeStats?

    var body: some View {
        // Three ways to seat the meters, widest first: full chips, chips with
        // the captions dropped, then a tighter row. ViewThatFits picks the
        // first that actually fits the window instead of crushing the chips.
        ViewThatFits(in: .horizontal) {
            chips(spacing: 28, showsLabels: true)
            chips(spacing: 14, showsLabels: true)
            chips(spacing: 10, showsLabels: false)
        }
        .task(id: refreshOn) {
            stats = try? await sidecar.lifetimeStats(now: Date())
        }
    }

    private func chips(spacing: CGFloat, showsLabels: Bool) -> some View {
        HStack(spacing: spacing) {
            MeterChip(
                icon: "flame.fill",
                label: "day streak",
                value: stats.map { "\($0.streakDays)" } ?? "—",
                tint: PyLadderPalette.streak,
                showsLabel: showsLabels,
                pips: streakPips
            )
            MeterChip(
                icon: "bolt.fill", label: "best wpm",
                value: stats?.bestWordsPerMinute.map { String(format: "%.0f", $0) } ?? "—",
                tint: PyLadderPalette.accent,
                showsLabel: showsLabels
            )
            MeterChip(
                icon: "star.fill", label: "mastered",
                value: stats.map { "\($0.mastered)" } ?? "—",
                tint: PyLadderPalette.subtle,
                showsLabel: showsLabels
            )
        }
    }

    /// The freeze count the streak chip shows as pips: how many are still in hand
    /// out of the budget earned.
    ///
    /// It reports freezes *remaining after the current run has spent them* rather
    /// than the raw budget — a run standing on its last freeze has none to offer,
    /// and claiming otherwise is the same lie in a friendlier voice. Showing it at
    /// all is what makes the streak number legible: a run bridged by freezes counts
    /// days the calendar draws as empty, so a learner who counts filled squares
    /// gets a smaller number than the header and concludes the header is broken.
    private var streakPips: (held: Int, total: Int)? {
        guard let stats, stats.freezeBudget > 0 else { return nil }
        return (held: stats.freezesLeft, total: stats.freezeBudget)
    }
}
