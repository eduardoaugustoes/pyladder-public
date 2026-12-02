import SwiftUI
import PyLadderKit
import PyLadderEditor
import PyLadderLanguages

/// Adapts the editor component's `EditorEdit` to the session's capture token, so
/// the analytics engine (which the trainer shares) keeps its exact wire format.
private extension EditorEdit {
    var asToken: Keystroke.Token {
        switch kind {
        case .insert(let s): return .character(Character(s))
        case .delete:        return .backspace
        case .newline:       return .newline
        }
    }
}

/// The live typing session — the v1 spine screen, and the one the owner sees
/// every day. A thin observer over `TypingSession` (the headless brain in
/// `PyLadderKit`): it forwards keystrokes and renders `phase`, `liveStats`, and
/// the climb meters. It holds no logic — grading, FSRS, and export all happen in
/// the package behind `session.submit()`.
struct TypingSessionView: View {
    @Bindable var session: TypingSession
    /// The language being typed: its grammar and highlighter.
    let profile: LanguageProfile
    /// Gate the session behind an explicit Start. Content renders (blurred)
    /// underneath so you preview what's coming, then commit by clicking Start.
    @State private var hasStarted = false
    /// Long-line presentation, remembered across launches. Wrap by default: the
    /// alternative failure is silent, since an over-wide line just leaves the
    /// viewport with nothing on screen to say so.
    @AppStorage("editor.wrapsLines") private var wrapsLines = true
    /// Milestones waiting to be shown, oldest first. A queue rather than a single
    /// value because a pass can both finish one concept and open the next, and
    /// neither event should be dropped.
    @State private var milestones: [ConceptMilestone] = []
    /// The atom whose entry briefing has already been requested, so re-renders
    /// of the same prompt do not re-ask the sidecar.
    @State private var briefedAtom: Int?
    /// What the current atom composes, when the learner genuinely owns some of
    /// it. Nil is the common case and renders nothing.
    @State private var synthesis: ConceptSynthesis?
    /// The concept the current atom belongs to, so the verdict can report the
    /// progress it just made rather than only announcing completions.
    @State private var conceptProgress: ConceptProgress?
    /// The predict card owed before this concept's first atom (engine item
    /// E13), shown once the milestones are read. Nil for most atoms.
    @State private var preRead: RecallCard?

    var body: some View {
        content
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .blur(radius: hasStarted ? 0 : 14)
            // Disabled under a briefing too, not only before Start. The briefing's
            // "Start drilling" and the drill's Submit are both ⌘↵; with the drill
            // still enabled underneath, the keypress meant to close the briefing
            // could submit an empty editor — three lapsed atoms in the live DB.
            .disabled(!hasStarted || !milestones.isEmpty || preRead != nil)
            .overlay {
                if !hasStarted { StartGate(onStart: start) }
            }
            .overlay {
                // Milestones sit ABOVE the drill so the atom is never painted
                // first and then covered — the card is the first thing seen
                // when territory is new.
                if let milestone = milestones.first {
                    ConceptMilestoneView(milestone: milestone) {
                        withAnimation {
                            milestones = Array(milestones.dropFirst())
                        }
                    }
                    .transition(.opacity)
                } else if let card = preRead {
                    preReadPanel(card)
                }
            }
            // Keyed on BOTH, because either can be the last to arrive. The atom
            // is loaded during `.idle` to paint the blurred preview, so
            // `servedAtomID` is usually set BEFORE the gate lifts — and
            // `checkMilestones` returns early while `hasStarted` is false. With
            // only the atom id as the key the task never re-runs after Start,
            // and the briefing is dropped for good: A165 asked for
            // @total_ordering with no lesson, twice, for exactly this reason.
            .task(id: MilestoneTrigger(atomID: servedAtomID, started: hasStarted)) {
                await checkMilestones()
            }
            // The verdict's concept line must reflect the review that just ran.
            // `servedAtomID` is nil once graded, so the milestone task cannot
            // supply it — and its value was read BEFORE the submit, one review
            // out of date.
            .task(id: session.attempted) { await refreshConceptProgress() }
            .task {
                // Preview a real atom (blurred) without committing — so the
                // start screen shows genuine content, not a placeholder.
                if case .idle = session.phase { await session.loadNext() }
            }
    }

    /// Composite key for the milestone task: a briefing is owed once an atom is
    /// on screen AND the learner has committed by pressing Start. Watching only
    /// one of the two misses whichever settles last.
    private struct MilestoneTrigger: Equatable {
        let atomID: Int?
        let started: Bool
    }

    /// The atom currently on screen, or nil in any non-drilling phase. Drives the
    /// milestone check: a NEW atom id is the one moment worth asking the sidecar
    /// whether territory just changed.
    private var servedAtomID: Int? {
        if case .typing(let prompt) = session.phase { return prompt.atomID }
        return nil
    }

    /// Ask the sidecar whether this atom opens a concept, and whether any award
    /// just became due.
    ///
    /// Firing is a side effect of asking, so this must be asked exactly once per
    /// atom — `briefedAtom` guards the re-render case, since a SwiftUI body can
    /// evaluate many times for one prompt.
    private func checkMilestones() async {
        guard hasStarted, let atomID = servedAtomID, briefedAtom != atomID else { return }
        briefedAtom = atomID
        guard let state = try? await session.connection.conceptState(
            now: Date(), atomID: atomID
        ) else { return }
        synthesis = state.synthesis
        conceptProgress = state.concepts.first { $0.atoms.contains(atomID) }
        // Awards first: finishing an idea should be celebrated before being
        // handed the next one.
        // Then any briefing-only concept this one leans on (E21), before its
        // own entry, so the opener is read first.
        let queued = state.awards + state.briefings + [state.entry].compactMap { $0 }
        if !queued.isEmpty {
            withAnimation { milestones.append(contentsOf: queued) }
        }
        // After the briefing, before the atom: predict, then write (E13).
        preRead = state.preRead
    }

    /// The pre-read card over the drill, on the milestone scrim.
    private func preReadPanel(_ card: RecallCard) -> some View {
        ZStack {
            Rectangle().fill(.ultraThinMaterial).ignoresSafeArea()
            RecallPracticeScreen(recallService: session.connection, preRead: card) {
                withAnimation { preRead = nil }
            }
            .id(card.cardKey)
            .frame(maxWidth: 680)
            .background(
                RoundedRectangle(cornerRadius: 22, style: .continuous)
                    .fill(PyLadderPalette.editorFill)
            )
            .padding(40)
        }
        .transition(.opacity)
    }

    /// Re-read the concept the just-graded atom belongs to, after its review.
    ///
    /// Deliberately passes no atom id: this is a read, and passing one would
    /// fire the entry briefing a second time for an atom already drilled.
    private func refreshConceptProgress() async {
        guard case .graded(let prompt, _, _) = session.phase else { return }
        guard let state = try? await session.connection.conceptState(
            now: Date(), atomID: nil
        ) else { return }
        conceptProgress = state.concepts.first { $0.atoms.contains(prompt.atomID) }
    }

    private func start() {
        // Lifting the gate flips `hasStarted`, which changes the editor's identity
        // and rebuilds it enabled — so it self-focuses (EditorView.focusWhenReady).
        // No parent @FocusState is needed; a dangling one only raced that mechanism
        // and intermittently left the caret unfocused.
        withAnimation(.easeOut(duration: 0.35)) { hasStarted = true }
    }


    // MARK: Content — switches on the session phase

    @ViewBuilder
    private var content: some View {
        switch session.phase {
        case .idle, .loading:
            LoadingCard()
        case .typing(let prompt):
            typingCard(prompt)
        case .graded(let prompt, let record, let review):
            VerdictCard(
                prompt: prompt,
                record: record,
                review: review,
                sidecar: session.connection,
                conceptProgress: conceptProgress,
                onNext: { Task { await session.advance() } },
                onRetry: { session.retryCurrent() }
            )
        case .failed(let error):
            FailureCard(error: error, onRetry: { Task { await session.loadNext() } })
        }
    }

    // Two-panel layout (LeetCode-style): the problem on the left, the editor +
    // live stats + Submit on the right. Same capture/grade logic, split for room.
    private func typingCard(_ prompt: TypingSession.Prompt) -> some View {
        HStack(spacing: 0) {
            // LEFT — the problem panel (scrollable, room for long prompts/examples)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    // Above the prompt, not over it: a synthesis informs without
                    // interrupting, unlike a once-ever milestone.
                    if let synthesis { SynthesisBanner(synthesis: synthesis) }
                    PromptCard(prompt: prompt)
                    // The per-atom history: "how have I done on THIS algorithm" —
                    // the second stats scope, distinct from the header's all-time
                    // view and the editor's live run.
                    AtomHistoryStrip(sidecar: session.connection, atomID: prompt.atomID)
                }
                .padding(28)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            Rectangle().fill(Color.white.opacity(0.06)).frame(width: 1)

            // RIGHT — the editor panel
            VStack(spacing: 18) {
                // Long-line control. Wrap is the default because the alternative
                // failure is silent: an over-wide line simply leaves the viewport
                // and the learner cannot tell there is more text.
                HStack {
                    Spacer()
                    Button {
                        wrapsLines.toggle()
                    } label: {
                        Label(wrapsLines ? "Wrap" : "Scroll",
                              systemImage: wrapsLines
                                  ? "text.append"
                                  : "arrow.left.and.right")
                            .font(.system(size: 11, weight: .medium))
                            .labelStyle(.titleAndIcon)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(wrapsLines ? Color.accentColor : .secondary)
                    .help(wrapsLines
                          ? "Long lines continue on the next row. Click to scroll sideways instead."
                          : "Long lines stay on one row. Click to wrap them instead.")
                    .keyboardShortcut("w", modifiers: [.command, .option])
                }
                .padding(.horizontal, 4)

                EditorView(
                    configuration: EditorConfiguration(
                        language: profile.editing(graderType: prompt.graderType).editor,
                        initialText: "",
                        captureTiming: true,
                        highlighting: false,   // v1 stub; flip on when tree-sitter lands
                        wrapsLines: wrapsLines
                    ),
                    // A Hack atom inside PHP gets Hack's words (E7).
                    tokenProvider: profile.editing(graderType: prompt.graderType).tokens(),
                    onEvent: { event in
                        switch event {
                        case .textChanged(let text):
                            session.setText(text)
                        case .edit(let edit):
                            session.record(edit.asToken)
                        case .submitted:
                            Task { await session.submit() }
                        }
                    }
                )
                // Fresh editor per atom (clean reset, no mirror-in) AND on Start:
                // the editor self-focuses in makeNSView, but only once it's created
                // ENABLED. While gated it renders `.disabled`, so a disabled view
                // can't take first responder. Rebuilding it when `hasStarted` flips
                // re-runs makeNSView now-enabled, so it focuses itself as the gate
                // lifts — the same reliable path used on every atom transition.
                .id(EditorIdentity(atomID: prompt.atomID, started: hasStarted))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(
                    RoundedRectangle(cornerRadius: 14)
                        .fill(PyLadderPalette.editorFill)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 14)
                        .strokeBorder(Color.white.opacity(0.12), lineWidth: 1.5)
                )

                LiveStatsBar(stats: session.liveStats)

                Button(action: { Task { await session.submit() } }) {
                    Text("Submit  ⌘↵")
                        .font(.system(size: 16, weight: .bold, design: .rounded))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 16)
                }
                .buttonStyle(ClimbButtonStyle())
                .keyboardShortcut(.return, modifiers: .command)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(28)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// The editor's SwiftUI identity: a change rebuilds the editor, which re-runs its
/// self-focus. It changes on a new atom (fresh, empty editor) and when the Start
/// gate lifts (so the now-enabled editor focuses). Both are points where the
/// editor is empty, so rebuilding never discards typed text.
private struct EditorIdentity: Hashable {
    let atomID: Int
    let started: Bool
}

// MARK: - Start gate (blurred-preview → click to begin)

private struct StartGate: View {
    let onStart: () -> Void
    @State private var appeared = false

    var body: some View {
        VStack(spacing: 20) {
            Image(systemName: "chevron.up.chevron.down")
                .font(.system(size: 40, weight: .heavy))
                .foregroundStyle(PyLadderPalette.accent)
            VStack(spacing: 6) {
                Text("Ready to climb?")
                    .font(.system(size: 26, weight: .heavy, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                Text("Your next atom is loaded and waiting behind this screen.")
                    .font(.system(size: 14, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
            }
            Button(action: onStart) {
                Text("Start  ⌘↵")
                    .font(.system(size: 16, weight: .bold, design: .rounded))
                    .frame(minWidth: 200)
                    .padding(.vertical, 15)
            }
            .buttonStyle(ClimbButtonStyle())
            .keyboardShortcut(.return, modifiers: .command)
        }
        .padding(40)
        .background(
            RoundedRectangle(cornerRadius: 22)
                .fill(.ultraThinMaterial)
                .overlay(RoundedRectangle(cornerRadius: 22)
                    .strokeBorder(Color.white.opacity(0.1), lineWidth: 1))
                .shadow(color: .black.opacity(0.35), radius: 30, y: 12)
        )
        .scaleEffect(appeared ? 1 : 0.94)
        .opacity(appeared ? 1 : 0)
        .onAppear { withAnimation(.spring(response: 0.4, dampingFraction: 0.8)) { appeared = true } }
    }
}

// MARK: - Prompt

private struct PromptCard: View {
    let prompt: TypingSession.Prompt

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 8) {
                Text(prompt.atomLabel)
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .padding(.horizontal, 9).padding(.vertical, 4)
                    .background(Capsule().fill(Color.white.opacity(0.06)))
                    .textSelection(.enabled)
                Label(prompt.graderType, systemImage: "curlybraces")
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.accent)
                    .padding(.horizontal, 9).padding(.vertical, 4)
                    .background(Capsule().fill(PyLadderPalette.accent.opacity(0.14)))
                if !prompt.category.isEmpty {
                    Text(prompt.category)
                        .font(.system(size: 11, weight: .bold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .padding(.horizontal, 9).padding(.vertical, 4)
                        .background(Capsule().fill(Color.white.opacity(0.06)))
                        .lineLimit(1)
                }
                Spacer()
                RetentionRing(retrievability: prompt.retrievability, isNew: prompt.isNew)
            }
            // Prefer BIG, readable text that uses the generous left column. The
            // panel is a ScrollView, so long prompts wrap to as many lines as they
            // need and scroll — we never shrink the font to cram (that made short
            // prompts tiny and left the space empty). No line cap, no scale-down.
            ProblemStatementView(text: prompt.text, style: .practice)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(28)
        .background(
            RoundedRectangle(cornerRadius: 18)
                .fill(PyLadderPalette.card)
                .shadow(color: .black.opacity(0.25), radius: 20, y: 8)
        )
    }
}

/// The per-atom history card — this atom's durable track record. Shows the one
/// legible memory signal ("review in N days" / "overdue by N") plus honest
/// counters (reps, passes, lapses, best WPM). Loaded per atom; hidden entirely
/// until the atom has been attempted at least once, so a brand-new atom shows no
/// empty scaffolding.
private struct AtomHistoryStrip: View {
    let sidecar: any Sidecar
    let atomID: Int

    @State private var stats: AtomStats?

    var body: some View {
        Group {
            if let stats, stats.reps > 0 {
                loaded(stats)
            }
        }
        .task(id: atomID) {
            stats = try? await sidecar.atomStats(atomID: atomID, now: Date())
        }
    }

    private func loaded(_ s: AtomStats) -> some View {
        HStack(spacing: 20) {
            dueBadge(s)
            counter("\(s.passes)/\(s.reps)", "passed")
            if s.lapses > 0 { counter("\(s.lapses)", "lapses") }
            if let best = s.bestWordsPerMinute {
                counter(String(format: "%.0f", best), "best wpm")
            }
            Spacer()
        }
        .padding(.horizontal, 20).padding(.vertical, 14)
        .background(RoundedRectangle(cornerRadius: 14).fill(PyLadderPalette.card.opacity(0.6)))
    }

    /// The days-until-due signal, framed as an action: ahead of schedule, due
    /// today, or overdue. Overdue tints toward the streak/warn colour.
    @ViewBuilder
    private func dueBadge(_ s: AtomStats) -> some View {
        if let days = s.daysUntilDue {
            let rounded = Int(days.rounded())
            let (text, tint): (String, Color) = {
                if rounded > 0 { return ("review in \(rounded)d", PyLadderPalette.accent) }
                if rounded == 0 { return ("due today", PyLadderPalette.streak) }
                return ("overdue \(-rounded)d", PyLadderPalette.streak)
            }()
            Label(text, systemImage: "clock.arrow.circlepath")
                .font(.system(size: 12, weight: .bold, design: .rounded))
                .foregroundStyle(tint)
        }
    }

    private func counter(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value)
                .font(.system(size: 15, weight: .heavy, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text(label)
                .font(.system(size: 9, weight: .bold, design: .rounded))
                .tracking(0.6)
                .foregroundStyle(PyLadderPalette.subtle)
        }
    }
}

private struct RetentionRing: View {
    let retrievability: Double
    // Newness is an explicit fact from the server (never reviewed), NOT inferred
    // from retrievability — a just-reviewed atom also sits at 1.0, and inferring
    // from the number mislabelled those as "new". Recall % always shows once the
    // atom has been reviewed, even at 100%.
    let isNew: Bool

    var body: some View {
        HStack(spacing: 7) {
            ZStack {
                Circle().stroke(Color.white.opacity(0.1), lineWidth: 3)
                if isNew {
                    // A dashed ring reads as "unfilled / not yet earned", not a full 100%.
                    Circle()
                        .stroke(PyLadderPalette.accent.opacity(0.7),
                                style: .init(lineWidth: 3, lineCap: .round, dash: [2, 3]))
                } else {
                    Circle()
                        .trim(from: 0, to: max(0.02, min(1, retrievability)))
                        .stroke(PyLadderPalette.streak, style: .init(lineWidth: 3, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                }
            }
            .frame(width: 18, height: 18)
            Text(isNew ? "new" : "\(Int((retrievability * 100).rounded()))% recall")
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(isNew ? PyLadderPalette.accent : PyLadderPalette.subtle)
        }
    }
}

// MARK: - Live stats

private struct LiveStatsBar: View {
    let stats: CaptureStats

    var body: some View {
        HStack(spacing: 0) {
            // Thinking/typing rather than WPM. WPM divides characters by five —
            // a prose convention that means little for `node.next.next.val` —
            // and on a code drill it is dominated by hesitation anyway, so it
            // reports thinking time wearing a typing-speed label. The split says
            // the same thing honestly.
            stat(
                "THINK / TYPE",
                "\(Int(stats.thinkingSeconds.rounded()))s / \(Int(stats.typingSeconds.rounded()))s",
                "brain"
            )
            divider
            stat("PAUSES", "\(stats.pauses.count)", "pause.circle")
            divider
            stat("FIXES", "\(stats.backspaceCount)", "delete.left")
            divider
            stat("TIME", String(format: "%.1fs", stats.seconds), "clock")
        }
        .padding(.vertical, 14)
        .background(
            RoundedRectangle(cornerRadius: 14)
                .fill(PyLadderPalette.editorFill.opacity(0.6))
        )
    }

    private func stat(_ label: String, _ value: String, _ icon: String) -> some View {
        VStack(spacing: 5) {
            Image(systemName: icon)
                .font(.system(size: 13))
                .foregroundStyle(PyLadderPalette.accent.opacity(0.85))
            Text(value)
                .font(.system(size: 20, weight: .bold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
                .contentTransition(.numericText())
                .animation(.snappy, value: value)
            Text(label)
                .font(.system(size: 9, weight: .bold, design: .rounded))
                .tracking(1.2)
                .foregroundStyle(PyLadderPalette.subtle)
        }
        .frame(maxWidth: .infinity)
    }

    private var divider: some View {
        Rectangle().fill(Color.white.opacity(0.07)).frame(width: 1, height: 34)
    }
}

// MARK: - Verdict

private struct VerdictCard: View {
    let prompt: TypingSession.Prompt
    let record: AttemptRecord
    let review: ReviewResult
    let sidecar: any Sidecar
    /// The concept this atom belongs to, when it belongs to one. Mastering an
    /// atom inside a concept used to read exactly like mastering one outside
    /// any — the system only spoke at completion, so four atoms could be
    /// mastered in silence.
    var conceptProgress: ConceptProgress?
    let onNext: () -> Void
    let onRetry: () -> Void

    @State private var complexity: AtomComplexity?

    private var passed: Bool { record.grade.passed }

    /// When the atom next comes back. A lapse (or a short interval) rounds to 0
    /// whole days, so "soon" reads better than "+0d"; otherwise the day count.
    private var nextReviewText: String {
        review.nextIntervalDays <= 0 ? "soon" : "+\(review.nextIntervalDays)d"
    }

    /// Elapsed time split into hesitation and keystrokes. Whole seconds: the
    /// distinction being drawn is "did I know this" — a resolution finer than a
    /// second implies a precision the reading does not carry.
    private var recallSplitText: String {
        let thinking = Int(record.stats.thinkingSeconds.rounded())
        let typing = Int(record.stats.typingSeconds.rounded())
        return "\(thinking)s / \(typing)s"
    }

    private var fixesLabel: String {
        record.stats.backspaceCount == 1 ? "fix" : "fixes"
    }

    /// Below this, a pass on a still-"new" atom must have followed a miss.
    /// Measured against the scheduler: a clean first pass yields ~2.3 days of
    /// stability, while a pass recorded after a failed attempt yields ~0.25 —
    /// the miss is already in the atom's history and drags the estimate down.
    /// Any value between the two works; 1.0 sits comfortably in the gap.
    private static let cleanFirstPassStabilityDays: Double = 1.0

    /// How the pre-attempt prediction turned out. A first sighting is named as
    /// such — "0% recall" would be wrong, since the atom was never forgotten,
    /// only never seen.
    private var recallOutcomeText: String {
        let atom = prompt.atomLabel
        // `isNew` describes the atom as it was LOADED, and a retry re-serves the
        // same prompt — so after a failed first go it still claims the atom is
        // unseen. `isLapse` comes from the review that just ran and knows better:
        // it is true only when an already-learned atom was failed.
        if review.isLapse {
            return "\(atom) · slipped — it comes back sooner"
        }
        if prompt.isNew {
            // A first pass on an unseen atom lands at the GOOD first-review
            // stability. A pass that follows a miss lands far lower, because the
            // miss is already in the atom's history — so the stability the review
            // just returned distinguishes the two without extra plumbing.
            let clean = review.stability >= Self.cleanFirstPassStabilityDays
            if passed {
                return clean
                    ? "\(atom) · first sight, first pass"
                    : "\(atom) · passed after a miss"
            }
            return "\(atom) · first sight"
        }
        let recall = Int((prompt.retrievability * 100).rounded())
        return passed
            ? "\(atom) · \(recall)% recall — held"
            : "\(atom) · \(recall)% recall — slipped"
    }

    /// How far this atom moved its CONCEPT, and what remains for the award.
    ///
    /// Shown only while the award is unearned: once earned, the milestone card
    /// has already said so and repeating it here would be noise.
    private func conceptLine(_ progress: ConceptProgress) -> some View {
        let remaining = progress.total - progress.mastered
        // Mastery matures over weeks, so `mastered` alone reads 0 through a
        // long stretch of genuine work — a demoralising and misleading answer
        // on the screen that just said the atom was recalled. The count shown
        // is what the learner has MET; the maturing tail is named separately so
        // the award condition stays honest without erasing the progress.
        let maturing = progress.started - progress.mastered
        return HStack(spacing: 6) {
            Image(systemName: "circle.hexagongrid")
                .font(.system(size: 11))
            // Concept titles run to 48 characters, which wraps to two lines and
            // shoves the count out of alignment with the stats above it. The
            // count and the remainder are the part that must stay readable, so
            // the title yields first.
            Text(progress.title)
                .font(.system(size: 11.5, weight: .semibold, design: .rounded))
                .lineLimit(1)
                .truncationMode(.tail)
                .layoutPriority(-1)
            Text("\(progress.started)/\(progress.total)")
                .fixedSize()
                .font(.system(size: 11.5, weight: .bold, design: .monospaced))
            Text(conceptRemainder(remaining: remaining, maturing: maturing))
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
                .fixedSize()
        }
        .foregroundStyle(PyLadderPalette.accent)
        .frame(maxWidth: 420, alignment: .leading)
    }

    /// What still stands between here and the award.
    ///
    /// Two different situations, and conflating them is what made the line
    /// unhelpful: atoms never met need WORK, atoms met but immature need only
    /// TIME. When every atom has been met, saying "2 still maturing" tells the
    /// learner to keep reviewing rather than implying untouched material.
    private func conceptRemainder(remaining: Int, maturing: Int) -> String {
        if remaining == 0 { return "· earned" }
        let unmet = remaining - maturing
        if unmet == 0 {
            return maturing == 1
                ? "· one atom still maturing"
                : "· \(maturing) atoms still maturing"
        }
        return unmet == 1 ? "· one atom to meet" : "· \(unmet) atoms to meet"
    }

    /// Progress toward the 21-day mastery line, on the same log scale the
    /// Progress screen's bars use — so the share shown here and the bar shown
    /// there can never disagree about how far along this atom is.
    private var masteryBar: some View {
        let share = masteryProgress(stability: review.stability)
        let mastered = review.stability >= masteryStabilityDays
        return VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(mastered ? "mastered" : "toward mastery")
                    .font(.system(size: 11, weight: .medium, design: .rounded))
                    .foregroundStyle(.secondary)
                Spacer()
                Text("\(Int((share * 100).rounded()))%")
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .foregroundStyle(mastered ? PyLadderPalette.pass : PyLadderPalette.accent)
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.primary.opacity(0.08))
                    Capsule()
                        .fill(mastered ? PyLadderPalette.pass : PyLadderPalette.accent)
                        .frame(width: geo.size.width * CGFloat(share))
                }
            }
            .frame(height: 6)
        }
        .frame(maxWidth: 340)
    }

    /// The Python habit this failed attempt shows (spec §6 step 3). Never on a
    /// pass: `shownFalseFriend` is nil then.
    private func falseFriendNote(_ friend: FalseFriend) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(friend.shownLabel)
                .font(.system(size: 12, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.fail)
            Text(friend.note)
                .font(.system(size: 13))
                .foregroundStyle(PyLadderPalette.title)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: 420, alignment: .leading)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(PyLadderPalette.fail.opacity(0.08))
        )
    }

    var body: some View {
        VStack(spacing: 22) {
            VStack(spacing: 12) {
                Image(systemName: passed ? "checkmark.circle.fill" : "arrow.uturn.left.circle.fill")
                    .font(.system(size: 54))
                    .foregroundStyle(passed ? PyLadderPalette.pass : PyLadderPalette.fail)
                    .symbolEffect(.bounce, value: passed)
                Text(passed ? "Locked in." : "Not yet — it comes back sooner.")
                    .font(.system(size: 20, weight: .heavy, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                // Close the loop the drill screen opened: it showed a recall
                // estimate (or "new") before the attempt, and until now nothing
                // said how that prediction turned out.
                Text(recallOutcomeText)
                    .font(.system(size: 12, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
                if !record.grade.detail.isEmpty {
                    Text(record.grade.detail)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .multilineTextAlignment(.center)
                }
                if let friend = record.grade.shownFalseFriend {
                    falseFriendNote(friend)
                }
                if let caret = record.grade.caretView {
                    // Leading-aligned and monospaced on purpose: the `^` only
                    // means anything if its column lines up with the character
                    // above it, which centering would destroy.
                    Text(caret)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.fail)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                        .background(
                            RoundedRectangle(cornerRadius: 8)
                                .fill(Color.primary.opacity(0.05))
                        )
                }
            }

            // What actually CHANGED, not what you typed. The review call already
            // returns the new stability and the app is built around that number
            // (it is what the Memory screen charts) — showing only the resulting
            // interval reported the consequence while hiding the cause.
            VStack(spacing: 14) {
                HStack(spacing: 14) {
                    resultStat(String(format: "%.1fd", review.stability), "stability")
                    // Always the interval — even a lapse schedules a next review
                    // (sooner, which the headline already promises). The literal
                    // word "lapse" as a value read as broken.
                    resultStat(nextReviewText, "next review")
                    // Thinking vs typing is the recall signal: the same elapsed
                    // time split one way means you knew it, split the other means
                    // you reconstructed it. Computed on every attempt and, until
                    // now, displayed nowhere in the app.
                    resultStat(recallSplitText, "thinking / typing")
                    resultStat("\(record.stats.backspaceCount)", fixesLabel)
                }
                masteryBar
                if let complexity { ComplexityBlock(complexity: complexity) }
                if let conceptProgress, !conceptProgress.awarded {
                    conceptLine(conceptProgress)
                }
            }

            VStack(spacing: 10) {
                Button(action: onNext) {
                    Text(passed ? "Next atom  ⌘↵" : "Try the next  ⌘↵")
                        .font(.system(size: 15, weight: .bold, design: .rounded))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                }
                .buttonStyle(ClimbButtonStyle())
                .keyboardShortcut(.return, modifiers: .command)

                // On a miss, offer a no-stakes retype of the SAME prompt — practice
                // only, never graded or scheduled. ⌘R re-enters the atom so the
                // learner can type it once cleanly after reviewing the concept.
                if !passed {
                    Button(action: onRetry) {
                        Text("Try again (practice)  ⌘R")
                            .font(.system(size: 13, weight: .semibold, design: .rounded))
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 10)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(PyLadderPalette.subtle)
                    .keyboardShortcut("r", modifiers: .command)
                }
            }
        }
        .frame(maxWidth: 520)
        .padding(30)
        .background(
            RoundedRectangle(cornerRadius: 20)
                .fill(PyLadderPalette.card)
                .shadow(color: .black.opacity(0.28), radius: 22, y: 10)
        )
        .padding(28)
        .task(id: prompt.atomID) { complexity = try? await sidecar.atomComplexity(atomID: prompt.atomID) }
    }

    private func resultStat(_ value: String, _ label: String) -> some View {
        VStack(spacing: 4) {
            Text(value)
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text(label)
                .font(.system(size: 10, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 12)
        .background(RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.editorFill.opacity(0.5)))
    }
}

/// Time and space of the reference solution per case, with the input that
/// produces each case, what each letter means, and why. Shown only on the
/// verdict card: before the attempt, `why` would name the technique.
private struct ComplexityBlock: View {
    let complexity: AtomComplexity

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if complexity.time.isEmpty {
                Text("No running cost: this code computes nothing.").font(.callout)
            } else {
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 4) {
                    GridRow {
                        Text("")
                        Text("time").font(.caption).foregroundStyle(.secondary)
                        Text("space").font(.caption).foregroundStyle(.secondary)
                        Text("when").font(.caption).foregroundStyle(.secondary)
                    }
                    ForEach(complexity.time, id: \.name) { row in
                        GridRow {
                            Text(row.name).font(.caption)
                            Text(row.bound).font(.system(.body, design: .monospaced))
                            Text(complexity.space.first { $0.name == row.name }?.bound ?? "—")
                                .font(.system(.body, design: .monospaced))
                            Text(row.when).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                if !complexity.sizes.isEmpty {
                    Text(complexity.sizes.map { "\($0.letter) = \($0.meaning)" }.joined(separator: " · "))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Text(complexity.why).font(.callout).fixedSize(horizontal: false, vertical: true)
            ForEach(complexity.alternatives, id: \.approach) { alt in
                Text("Other way: \(alt.approach) — \(alt.worstTime ?? "?") time, \(alt.worstSpace ?? "?") space (worst). \(alt.note)")
                    .font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 8).fill(Color.primary.opacity(0.05)))
    }
}

// MARK: - Loading / failure

private struct LoadingCard: View {
    var body: some View {
        VStack(spacing: 16) {
            ProgressView().controlSize(.large)
            Text("assembling your next atom…")
                .font(.system(size: 13, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
    }
}

private struct FailureCard: View {
    let error: SidecarError
    let onRetry: () -> Void

    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "exclamationmark.triangle.fill")
                .font(.system(size: 44))
                .foregroundStyle(PyLadderPalette.fail)
            Text("The sidecar hiccuped.")
                .font(.system(size: 18, weight: .heavy, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text(String(describing: error))
                .font(.system(size: 12, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
            Button("Retry", action: onRetry)
                .buttonStyle(ClimbButtonStyle())
        }
        .padding(30)
    }
}

// MARK: - Chrome (chips, buttons, background, palette)


private struct ClimbButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(.white)
            .padding(.horizontal, 22)
            .background(
                RoundedRectangle(cornerRadius: 12)
                    .fill(
                        LinearGradient(
                            colors: [PyLadderPalette.accent, PyLadderPalette.accentDeep],
                            startPoint: .top, endPoint: .bottom
                        )
                    )
            )
            .opacity(configuration.isPressed ? 0.82 : 1)
            .scaleEffect(configuration.isPressed ? 0.98 : 1)
            .animation(.snappy(duration: 0.12), value: configuration.isPressed)
    }
}

#Preview {
    TypingSessionView(
        session: TypingSession(
            sidecar: PreviewSidecar(),
            sink: PreviewSink()
        ),
        profile: LanguageProfiles.python
    )
    .frame(width: 760, height: 560)
}

/// Preview-only stubs so the canvas renders without spawning Python.
private struct PreviewSidecar: Sidecar {
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom {
        NextAtom(atomID: 1, prompt: "total = 7", name: "total", value: .int(7),
                 graderType: "parse", seed: seed, retrievability: 0.82, isNew: false)
    }
    func grade(_ request: GradeRequest) async throws -> GradeResult {
        GradeResult(passed: true)
    }
    func review(_ request: ReviewRequest) async throws -> ReviewResult {
        ReviewResult(nextIntervalDays: 3, isLapse: false, stability: 4.2,
                     difficulty: 5.0, lastReview: "", due: "")
    }
    func recordAttempt(_ request: RecordAttemptRequest) async throws {}
    func constellation(now: Date) async throws -> Constellation {
        Constellation(
            nodes: [
                ConstellationNode(atomID: 1, rule: "assign-int", category: "Syntax & Literals",
                                  difficulty: 1, depth: 0, state: .mastered, stability: 9, prerequisites: []),
                ConstellationNode(atomID: 2, rule: "dataclass-basic", category: "Object-Oriented Python",
                                  difficulty: 3, depth: 0, state: .learning, stability: 3, prerequisites: []),
                ConstellationNode(atomID: 3, rule: "dataclass-frozen", category: "Object-Oriented Python",
                                  difficulty: 6, depth: 1, state: .locked, stability: 0, prerequisites: [2]),
            ],
            categories: [
                "Syntax & Literals": ["total": 1, "mastered": 1],
                "Object-Oriented Python": ["total": 2, "learning": 1, "locked": 1],
            ]
        )
    }
    func reviewStats(now: Date) async throws -> ReviewStats {
        ReviewStats(totalAtoms: 315, reviewed: 78, dueNow: 41, new: 237,
                    learning: 35, young: 43, mature: 0, averageRetention: 0.84,
                    targetRetention: 0.9,
                    activity: [DayActivity(date: "2026-07-14", attempts: 32, passed: 19),
                               DayActivity(date: "2026-07-15", attempts: 13, passed: 5)])
    }
    func lifetimeStats(now: Date) async throws -> LifetimeStats {
        LifetimeStats(streakDays: 4, longestStreakDays: 4, freezeBudget: 1,
                      activeToday: false, mastered: 6, totalAtoms: 315,
                      bestWordsPerMinute: 69.7, totalAttempts: 103)
    }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats {
        AtomStats(atomID: atomID, reps: 5, passes: 3, lapses: 1,
                  bestWordsPerMinute: 42.0, reviewed: true, daysUntilDue: -2.0)
    }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
    func ladder(now: Date) async throws -> [LadderRow] {
        [
            LadderRow(atomID: 1, ladderOrder: 1, rule: "assign-int-literal",
                      concept: "integer assignment", tier: "beginner", difficulty: 1,
                      state: .mastered, daysUntilDue: 6.0),
            LadderRow(atomID: 2, ladderOrder: 2, rule: "comment-line",
                      concept: "comments", tier: "beginner", difficulty: 1,
                      state: .learning, daysUntilDue: -2.0),
            LadderRow(atomID: 50, ladderOrder: 50, rule: "dict-get-default",
                      concept: "dict.get with default", tier: "medium", difficulty: 5,
                      state: .available, daysUntilDue: nil),
            LadderRow(atomID: 100, ladderOrder: 100, rule: "adv-trie-insert-search",
                      concept: "trie", tier: "advanced", difficulty: 10,
                      state: .locked, daysUntilDue: nil),
        ]
    }
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget {
        PslTarget(symbol: ".", target: String(repeating: ".", count: 8),
                  stageName: "Tier 1 - bottom-row punctuation")
    }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict {
        PslVerdict(passedGate: true, adjustedWordsPerMinute: 38, netAccuracy: 0.96)
    }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats {
        PslSymbolStats(symbol: symbol, drills: 12, bestAdjustedWordsPerMinute: 41, mastered: false)
    }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress {
        PslProgress(
            totalDrills: 54, keysUnlocked: 5, keysAtLevel2: 0, requiredCoverage: 3,
            focus: "]", nextUp: "Clear ] mixed with ' and [ to reach Level 2.",
            keys: [
                PslKeyProgress(glyph: ".", level: 1, unlocked: true, drills: 13,
                               bestWordsPerMinute: 52, recentAccuracy: 1.0,
                               coveredPartners: [], neededPartners: [",", "'", "["],
                               coverage: [0, 3], transitions: []),
                PslKeyProgress(glyph: "]", level: 1, unlocked: true, drills: 35,
                               bestWordsPerMinute: 52, recentAccuracy: 0.97,
                               coveredPartners: ["."], neededPartners: ["'", "[", ","],
                               coverage: [1, 3], transitions: [
                                PslTransition(partner: ".", clean: true, bestWordsPerMinute: 52,
                                              reactionMilliseconds: 257, accuracy: 1.0, attempts: 29),
                                PslTransition(partner: "'", clean: false, slow: true, bestWordsPerMinute: 23,
                                              reactionMilliseconds: 647, accuracy: 1.0, attempts: 1),
                                PslTransition(partner: "[", clean: false, slow: true, bestWordsPerMinute: 20,
                                              reactionMilliseconds: 592, accuracy: 1.0, attempts: 1),
                               ]),
            ]
        )
    }
}

private struct PreviewSink: DataSink {
    func write(_ points: [DataPoint]) throws {}
}
