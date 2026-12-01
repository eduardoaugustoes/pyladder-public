import PyLadderEditor
import PyLadderKit
import SwiftUI

private extension EditorEdit {
    /// How much this edit grew the text. Mirrors `asToken` in
    /// `TypingSessionView` — the editor's vocabulary converted at the view
    /// boundary, so neither side learns about the other.
    var netChars: Int {
        switch kind {
        case .insert(let s): return s.count
        case .delete:        return -1
        case .newline:       return 1
        }
    }

    /// The committed grapheme, or nil for a delete (nothing was typed).
    var key: String? {
        switch kind {
        case .insert(let s): return s
        case .delete:        return nil
        case .newline:       return "\n"
        }
    }
}

/// APPLY's three lenses: Problems, Session, Results.
///
/// The session screen deliberately reuses the CODE › Practice layout rather than
/// inventing one — same prompt card, same editor, same live strip. What differs
/// is what the strip counts (conduct, not speed) and what the verdict says.
///
/// Every value these views render comes from `ApplySession`, which lives in
/// `PyLadderKit` and is tested. `PyLadderApp` is an `executableTarget` with no
/// test target, so nothing here can be asserted directly — which is why the
/// discipline lives one layer down: a constraint the session never exposes
/// cannot be drawn here, whatever this file does.

// MARK: - Problems

/// Pick a problem. Deliberately sparse: the whole point is that the prompt
/// underspecifies, so a rich preview would give away that there is something to
/// find before the session starts.
struct ApplyProblemsScreen: View {
    let sidecar: any Sidecar
    @Binding var startedProblemID: String?
    /// Picking a problem must also *go* there. Setting the id alone left the
    /// learner staring at the same list, which read as a dead button.
    var onPick: (() -> Void)?

    @State private var problems: [ApplyProblemSummary] = []
    @State private var loadError: String?
    @State private var difficultyFilter: String?
    @State private var hideSolved = false

    /// Grouped by TECHNIQUE — how you move through the data — because that is
    /// the level recognition happens at, and recognising the technique is the
    /// skill being trained. The variant (which shape of that technique) rides
    /// along on each row instead of nesting a second time: two levels of
    /// meaning, one level of indentation.
    ///
    /// Sorted on `groupKey`, not the label, so the picker walks teaching order
    /// rather than the alphabet. Rows sort on `difficultyRank`, not the band
    /// name, which would order them advanced, easy, hard, medium.
    private var groups: [(name: String, rows: [ApplyProblemSummary], solved: Int, total: Int)] {
        let visible = problems.filter { row in
            if hideSolved, row.solved { return false }
            if let difficultyFilter, row.difficulty != difficultyFilter { return false }
            return true
        }
        let keyed = Dictionary(grouping: visible) { $0.groupKey }
        // Totals count every problem in the technique, not just the visible
        // ones: "3 / 19" must not change meaning when a filter is on.
        let allKeyed = Dictionary(grouping: problems) { $0.groupKey }
        return keyed.keys.sorted().compactMap { key in
            guard let rows = keyed[key], let first = rows.first else { return nil }
            let all = allKeyed[key] ?? []
            return (
                first.group,
                rows.sorted { ($0.difficultyRank, $0.title) < ($1.difficultyRank, $1.title) },
                all.filter(\.solved).count,
                all.count
            )
        }
    }

    private var solvedCount: Int { problems.filter(\.solved).count }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header
                filterBar

                if let loadError {
                    Text(loadError)
                        .font(.system(size: 13, weight: .medium, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                }

                ForEach(groups, id: \.name) { group in
                    VStack(alignment: .leading, spacing: 0) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(group.name.uppercased())
                                .font(.system(size: 10, weight: .heavy, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle)
                                .kerning(1.2)
                            Spacer()
                            Text("\(group.solved) / \(group.total)")
                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                        }
                        .padding(.bottom, 8)

                        // One card per group, rows divided inside it. Twenty-six
                        // free-floating cards was a wall of boxes; the family is
                        // the unit worth seeing, not the individual problem.
                        VStack(spacing: 0) {
                            ForEach(Array(group.rows.enumerated()), id: \.element.id) { index, row in
                                if index > 0 {
                                    Divider().overlay(PyLadderPalette.bgTop.opacity(0.6))
                                }
                                problemRow(row)
                            }
                        }
                        .background(
                            RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.card)
                        )
                    }
                }
            }
            .padding(28)
        }
        .task {
            do {
                problems = try await sidecar.applyProblems()
                loadError = problems.isEmpty ? "No problems in the curriculum file." : nil
            } catch {
                loadError = "Could not load problems: \(error)"
            }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text("Pick a problem")
                    .font(.system(size: 22, weight: .heavy, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                Spacer()
                if !problems.isEmpty {
                    Text("\(solvedCount) / \(problems.count) solved")
                        .font(.system(size: 11, weight: .bold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                }
            }
            Text("Each prompt says less than the tests check. Ask before you code.")
                .font(.system(size: 12, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
    }

    private var filterBar: some View {
        HStack(spacing: 8) {
            ForEach(["easy", "medium", "hard", "advanced"], id: \.self) { level in
                chip(level, isOn: difficultyFilter == level) {
                    difficultyFilter = difficultyFilter == level ? nil : level
                }
            }
            Divider().frame(height: 16)
            chip("hide solved", isOn: hideSolved) { hideSolved.toggle() }
            Spacer()
        }
    }

    private func chip(_ label: String, isOn: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label)
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .foregroundStyle(isOn ? PyLadderPalette.bgBottom : PyLadderPalette.subtle)
                .padding(.horizontal, 10).padding(.vertical, 5)
                .background(
                    Capsule().fill(isOn ? PyLadderPalette.accent : PyLadderPalette.card)
                )
        }
        .buttonStyle(.plain)
    }

    private func problemRow(_ row: ApplyProblemSummary) -> some View {
        Button {
            startedProblemID = row.id
            onPick?()
        } label: {
            HStack(spacing: 12) {
                // Status first: what you have already done is the fastest way
                // to find what to do next.
                Image(systemName: row.solved
                      ? "checkmark.circle.fill"
                      : (row.attempts > 0 ? "circle.dotted" : "circle"))
                    .font(.system(size: 13))
                    .foregroundStyle(row.solved ? PyLadderPalette.pass : PyLadderPalette.subtle)
                    .frame(width: 16)

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(row.title)
                            .font(.system(size: 14, weight: .semibold, design: .rounded))
                            .foregroundStyle(PyLadderPalette.title)
                        // The ladder's real lesson, worn on the row: this one
                        // reads like a window and is not one. It is filed under
                        // the technique it actually needs, so the flag explains
                        // why a window-shaped problem is sitting over here.
                        if row.windowLike {
                            Text("looks like a window")
                                .font(.system(size: 9, weight: .bold, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.streak)
                                .padding(.horizontal, 5).padding(.vertical, 2)
                                .background(
                                    Capsule().fill(PyLadderPalette.streak.opacity(0.14))
                                )
                        }
                    }
                    Text(row.blurb)
                        .font(.system(size: 11, weight: .regular, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }

                Spacer(minLength: 12)

                // The second level of the hierarchy. Right-aligned in a fixed
                // column so the variants line up as a readable stripe down the
                // card rather than drifting with each title's length.
                if !row.variant.isEmpty {
                    Text(row.variant)
                        .font(.system(size: 10, weight: .medium, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle.opacity(0.85))
                        .lineLimit(1)
                        .frame(width: 132, alignment: .trailing)
                }

                if row.attempts > 0 && !row.solved {
                    Text("\(row.attempts)x")
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                }

                Text(row.difficulty)
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(difficultyColour(row.difficulty))
                    .padding(.horizontal, 7).padding(.vertical, 3)
                    .background(
                        Capsule().fill(difficultyColour(row.difficulty).opacity(0.15))
                    )
            }
            .padding(.horizontal, 16).padding(.vertical, 11)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func difficultyColour(_ level: String) -> Color {
        switch level {
        case "easy": PyLadderPalette.pass
        case "medium": PyLadderPalette.accent
        case "hard": PyLadderPalette.streak
        default: PyLadderPalette.fail
        }
    }
}

// MARK: - Session

/// The mock interview. Reuses Practice's shape: prompt on the left, editor
/// beneath, a live strip along the top.
struct ApplySessionScreen: View {
    @State private var session: ApplySession
    @State private var draft: String = ""
    @State private var question: String = ""
    @State private var expression: String = ""


    /// Handed the verdict when the session ends, so the results lens can show
    /// it. The session owns the score; this screen only forwards it.
    var onFinished: (ApplyVerdict) -> Void = { _ in }
    /// Abandon without submitting. Set by the shell, which owns navigation.
    var onLeave: (() -> Void)?

    init(
        sidecar: any Sidecar,
        problemID: String,
        onFinished: @escaping (ApplyVerdict) -> Void = { _ in },
        onLeave: (() -> Void)? = nil
    ) {
        _session = State(wrappedValue: ApplySession(sidecar: sidecar, problemID: problemID))
        self.onFinished = onFinished
        self.onLeave = onLeave
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            // `TimelineView` owns the schedule, so the countdown redraws once
            // a second without this view holding a timer.
            //
            // The obvious `Timer.publish` in a `private let` does not work here
            // and is worth naming: a `View` is a struct rebuilt on every body
            // evaluation, so that property makes a *new* publisher each time
            // and `.onReceive` resubscribes to one that has not fired yet. The
            // countdown sat at 15:00 for a whole session because of it.
            //
            // The session stays a pure function of an injected clock — the
            // schedule is a view concern, and `remainingSeconds(at:)` is the
            // seam that keeps it testable without waiting for real time.
            TimelineView(.periodic(from: .now, by: 1)) { context in
                ApplyLiveStrip(
                    asked: session.askedCount,
                    runs: session.runCount,
                    remainingSeconds: session.remainingSeconds(at: context.date),
                    onAbandon: onLeave
                )
            }

            HSplitView {
                // Left: the problem and everything asked about it. Scrolls,
                // because the transcript grows all session.
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        ApplyPromptCard(
                            prompt: session.prompt,
                            failedCount: session.failedCount,
                            phase: session.phase,
                            blocked: session.blocked
                        )
                        ApplyTranscript(exchanges: session.exchanges)
                    }
                    .padding(.trailing, 14)
                }
                .frame(minWidth: 320)

                // Right: the code. Same editor as CODE > Practice — APPLY is a
                // different thing to do in the same place, not a second editor.
                VStack(alignment: .leading, spacing: 12) {
                    EditorView(
                        configuration: EditorConfiguration(
                            language: .python,
                            initialText: "",
                            // Edits are timed because the ledger reads them:
                            // `thrash`, `t_first_edit` and A2's consequence
                            // window are all derived from them server-side.
                            // Each edit also carries its line and the committed
                            // key, so G5's line-region rule can fire and a
                            // session can be replayed rather than only
                            // summarised. Still not typing mechanics: nothing
                            // here scores speed or accuracy.
                            captureTiming: true,
                            highlighting: false,
                            wrapsLines: false
                        ),
                        onEvent: { event in
                            switch event {
                            case .textChanged(let text):
                                draft = text
                            case .edit(let edit):
                                // Size, position and the committed key — timed
                                // by the session rather than by
                                // `edit.offsetSeconds`, which is rebased to
                                // editor *attach*: here that is when coding
                                // began, so it lags the session's zero by the
                                // whole clarifying phase.
                                session.recordEdit(
                                    netChars: edit.netChars,
                                    line: edit.line,
                                    key: edit.key
                                )
                            case .submitted:
                                // Cmd-Return runs. It is the frequent action;
                                // submit ends the session and should not be one
                                // keystroke away from a reflex.
                                run()
                            }
                        }
                    )
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(
                        RoundedRectangle(cornerRadius: 14)
                            .fill(PyLadderPalette.editorFill)
                    )
                    .onAppear { session.beginCoding() }

                    ApplyScratchBar(
                        expression: $expression,
                        symbolName: session.symbolName,
                        isBusy: session.isScratching,
                        onTry: { Task { await session.tryExpression(expression, source: draft) } }
                    )

                    if !session.scratches.isEmpty || !session.output.isEmpty {
                        ApplyConsole(
                            output: session.output,
                            scratches: session.scratches
                        )
                        .frame(maxHeight: 190)
                    }

                    ApplySessionActions(
                        phase: session.phase,
                        hasVerdict: session.verdict != nil,
                        onRun: run,
                        onSubmit: {
                            // No navigation here: reaching `.finished` is what
                            // moves to Results, and the phase observer above
                            // owns that for every route.
                            Task { await session.submit() }
                        }
                    )
                }
                .frame(minWidth: 380)
            }

            if let failure = session.failure {
                // A broken wire is not a badly-phrased question, and the
                // learner cannot tell the two apart without being told.
                Text(failure)
                    .font(.system(size: 12, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.fail)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(
                        RoundedRectangle(cornerRadius: 10)
                            .fill(PyLadderPalette.fail.opacity(0.12))
                    )
            }

            ApplyAskField(question: $question, isAsking: session.isAsking) {
                let asked = question
                guard !asked.trimmingCharacters(in: .whitespaces).isEmpty else { return }
                question = ""
                Task { await session.ask(asked) }
            }
        }
        .padding(28)
        .task { await session.start() }
        // Leaving for Results is a consequence of the session ENDING, not of
        // one button being pressed. It used to live in the Submit closure,
        // which only renders while `phase == .ready` — so any other route to
        // `.finished` left the learner on a dead screen reading "see Results"
        // with nothing to take them there. Keyed on the phase, every route
        // arrives.
        .onChange(of: session.phase) { _, phase in
            guard phase == .finished, let verdict = session.verdict else { return }
            onFinished(verdict)
        }
    }

    private func run() {
        // beginCoding is idempotent and only advances from `clarifying`, so
        // calling it here covers the reopen path: a failing run returns the
        // session to clarifying, and the next run has to move it back out.
        session.beginCoding()
        let source = draft
        Task { await session.run(source: source) }
    }
}

/// Run and Submit. Two buttons, deliberately unequal.
///
/// Running is the loop's frequent action and stays available throughout.
/// Submitting ends the session and cannot be undone, so it is only offered once
/// every check passes — a learner cannot accidentally end a session on a
/// keystroke, and the ordering makes "get it green, then submit" the obvious
/// path rather than something to be told.
private struct ApplySessionActions: View {
    let phase: ApplySession.Phase
    /// Whether a verdict came back, so the ended-state message can be honest
    /// about whether there is anything on Results to see.
    var hasVerdict: Bool = true
    let onRun: () -> Void
    let onSubmit: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Button(action: onRun) {
                Label("Run", systemImage: "play.fill")
                    .font(.system(size: 13, weight: .bold, design: .rounded))
            }
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(phase == .finished)

            if phase == .ready {
                Button(action: onSubmit) {
                    Label("Submit", systemImage: "checkmark.seal.fill")
                        .font(.system(size: 13, weight: .bold, design: .rounded))
                }
                .keyboardShortcut("s", modifiers: [.command, .shift])
            }

            Spacer()

            if phase == .finished {
                // Only promise Results when there is a verdict to show. A save
                // that failed ends the session with nothing to open, and
                // sending the learner to an empty screen is worse than saying
                // so — the failure text above carries the reason.
                Text(hasVerdict
                     ? "Session ended — see Results."
                     : "Session ended, but the verdict could not be loaded.")
                    .font(.system(size: 12, weight: .medium, design: .rounded))
                    .foregroundStyle(hasVerdict ? PyLadderPalette.subtle : PyLadderPalette.fail)
            }
        }
    }
}

/// Conduct, not speed. Three cells — ASKED · RUNS · TIME.
///
/// Practice's strip has four (THINK/TYPE, PAUSES, FIXES, TIME) and no WPM cell,
/// by an explicit decision that WPM is wrong for code drills. The same reasoning
/// removes it here twice over: APPLY grades whether you asked, not how fast you
/// typed. `TO FIRST ASK` is deferred to v1.1 rather than shipped with a
/// threshold nobody has data for.
private struct ApplyLiveStrip: View {
    let asked: Int
    let runs: Int
    let remainingSeconds: Int
    /// Leaving without submitting. Nil hides the control, so the strip stays
    /// usable in a context that has nowhere to go back to.
    var onAbandon: (() -> Void)?

    @State private var confirmingAbandon = false

    var body: some View {
        HStack(spacing: 26) {
            cell("ASKED", "\(asked)")
            cell("RUNS", "\(runs)")
            cell("TIME", formatted(remainingSeconds))
            Spacer()
            if let onAbandon {
                // Submit used to be the only way out, and it cannot be undone.
                // Opening a problem by accident meant waiting out the timer, so
                // there has to be a door that is not the graded one.
                Button {
                    confirmingAbandon = true
                } label: {
                    Label("Leave", systemImage: "xmark")
                        .font(.system(size: 12, weight: .bold, design: .rounded))
                        .foregroundStyle(PyLadderPalette.subtle)
                }
                .buttonStyle(.plain)
                .help("Leave without submitting. This attempt is not graded.")
                .confirmationDialog(
                    "Leave this problem?",
                    isPresented: $confirmingAbandon,
                    titleVisibility: .visible
                ) {
                    Button("Leave without submitting", role: .destructive) { onAbandon() }
                    Button("Keep working", role: .cancel) { }
                } message: {
                    Text(
                        "Your questions and runs so far are kept as a record, "
                        + "but nothing is graded and the timer resets if you come back."
                    )
                }
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
        .background(RoundedRectangle(cornerRadius: 14).fill(PyLadderPalette.card))
    }

    private func cell(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
            Text(value)
                .font(.system(size: 18, weight: .heavy, design: .monospaced))
                .foregroundStyle(PyLadderPalette.title)
        }
    }

    /// Counts down. The ratified fork — a countdown makes the remaining budget
    /// legible, which is the pressure a real interview has.
    private func formatted(_ seconds: Int) -> String {
        String(format: "%d:%02d", seconds / 60, seconds % 60)
    }
}

private struct ApplyPromptCard: View {
    let prompt: String
    let failedCount: Int
    let phase: ApplySession.Phase
    /// Set when the run produced no checks at all. Shown ABOVE the pass/fail
    /// line, because "it did not compile" answers a different question from
    /// "how many checks failed".
    var blocked: ApplyRunBlocked?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ProblemStatementView(text: prompt)

            if let blocked {
                // A syntax error is not a withheld constraint, so the line and
                // the compiler's message cross freely. Nothing about the hidden
                // asserts is revealed by saying the code did not parse.
                Text("The code did not run.")
                    .font(.system(size: 14, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.fail)
                Text(blocked.summary)
                    .font(.system(size: 12, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .textSelection(.enabled)
                Text("No checks ran, so nothing has been proved either way.")
                    .font(.system(size: 13, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
            } else if failedCount > 0 {
                // How many, never which. The assert source IS the constraint the
                // learner is meant to discover by asking — and the session has
                // no property that could name it even if this view asked.
                Text("\(failedCount) check\(failedCount == 1 ? "" : "s") failed.")
                    .font(.system(size: 14, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.fail)
                Text("Something is still unstated. Ask.")
                    .font(.system(size: 13, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
            } else if phase == .ready {
                Text("Every check passed.")
                    .font(.system(size: 14, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.pass)
            }
        }
        .padding(28)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 18).fill(PyLadderPalette.card))
    }
}

/// The conversation, as a chat.
///
/// Two sides rather than two stacked lines: the learner's own words on the
/// right, the interviewer's on the left. The distinction is not decoration —
/// a transcript that is read back after a run has to make it obvious at a
/// glance which sentences were *asked* and which were *answered*, because only
/// the answers carry revealed constraints.
private struct ApplyTranscript: View {
    let exchanges: [ApplyExchange]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(exchanges) { exchange in
                ApplyBubble(text: exchange.question, side: .learner,
                            offsetSeconds: exchange.offsetSeconds)
                if let answer = exchange.answer {
                    ApplyBubble(text: answer, side: .interviewer, offsetSeconds: nil)
                } else {
                    ApplyTypingBubble()
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private enum ApplyBubbleSide {
    case learner, interviewer

    var alignment: HorizontalAlignment { self == .learner ? .trailing : .leading }
    var frameAlignment: Alignment { self == .learner ? .trailing : .leading }
    var fill: Color {
        self == .learner
            ? PyLadderPalette.accent.opacity(0.22)
            : PyLadderPalette.editorFill
    }
}

private struct ApplyBubble: View {
    let text: String
    let side: ApplyBubbleSide
    /// Shown only under the learner's own message, the way a chat client stamps
    /// the message it sent. Elapsed session time, not wall clock: the session is
    /// timed, and "at 4:12" is the number that means something afterwards.
    let offsetSeconds: Double?

    var body: some View {
        VStack(alignment: side.alignment, spacing: 3) {
            Text(text)
                .font(.system(size: 13, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
                .fixedSize(horizontal: false, vertical: true)
                .multilineTextAlignment(side == .learner ? .trailing : .leading)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .background(RoundedRectangle(cornerRadius: 14).fill(side.fill))

            if let offsetSeconds {
                Text(Self.stamp(offsetSeconds))
                    .font(.system(size: 10, weight: .medium, design: .rounded))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .padding(.horizontal, 4)
            }
        }
        // The bubble hugs its text and the *frame* takes the width, or every
        // bubble stretches the full column and the two sides stop reading as
        // sides at all.
        .frame(maxWidth: .infinity, alignment: side.frameAlignment)
    }

    static func stamp(_ seconds: Double) -> String {
        let whole = max(0, Int(seconds.rounded()))
        return String(format: "%d:%02d", whole / 60, whole % 60)
    }
}

/// The interviewer is still deciding. A chat shows the other side typing rather
/// than showing nothing, and the judge takes long enough that showing nothing
/// reads as a dropped question.
private struct ApplyTypingBubble: View {
    @State private var phase = 0

    var body: some View {
        HStack(spacing: 4) {
            ForEach(0..<3, id: \.self) { index in
                Circle()
                    .fill(PyLadderPalette.subtle)
                    .frame(width: 5, height: 5)
                    .opacity(phase == index ? 0.9 : 0.3)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(RoundedRectangle(cornerRadius: 14).fill(PyLadderPalette.editorFill))
        .frame(maxWidth: .infinity, alignment: .leading)
        .task {
            // A timer rather than a repeating animation: three discrete dots
            // stepping is what a chat client does, and it survives the view
            // being recreated when the transcript grows.
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 380_000_000)
                phase = (phase + 1) % 3
            }
        }
    }
}

/// Try one input against your own code.
///
/// The thing a real interview has and APPLY did not: a way to call your
/// function on an input you chose and see what comes back. Without it the only
/// feedback available was a count of failing checks, which teaches guessing at
/// the tests rather than reasoning about the code.
private struct ApplyScratchBar: View {
    @Binding var expression: String
    /// The symbol this problem asks for, so the hint names it. It used to be a
    /// fixed sliding-window call, shown on every problem.
    let symbolName: String
    var isBusy: Bool
    let onTry: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Text(">")
                .font(.system(size: 13, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)

            TextField(symbolName.isEmpty ? "Try it — call your code" : "Try it — \(symbolName)(…)", text: $expression)
                .textFieldStyle(.plain)
                .font(.system(size: 13, weight: .medium, design: .monospaced))
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(RoundedRectangle(cornerRadius: 10).fill(PyLadderPalette.editorFill))
                .onSubmit(onTry)
                .disabled(isBusy)

            if isBusy {
                ProgressView().controlSize(.small)
            }
        }
    }
}

/// What the code printed, and what your own inputs returned.
///
/// Both are the learner's own text echoed back, so neither discloses anything
/// about the hidden checks. What is deliberately NOT here is which ordinals
/// failed: that is a search signal a real interviewer never gives, and it would
/// let a session be hill-climbed without understanding the problem.
private struct ApplyConsole: View {
    let output: String
    let scratches: [ApplyScratch]

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !output.isEmpty {
                        ApplyConsoleSection(title: "OUTPUT") {
                            Text(output)
                                .foregroundStyle(PyLadderPalette.title)
                        }
                    }

                    ForEach(scratches) { scratch in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("> \(scratch.expression)")
                                .foregroundStyle(PyLadderPalette.accent)
                            if !scratch.output.isEmpty {
                                Text(scratch.output)
                                    .foregroundStyle(PyLadderPalette.subtle)
                            }
                            // Three outcomes, three colours. A raised exception
                            // is a RESULT -- finding out your function raises on
                            // `[]` is why you tried it -- so it is not styled as
                            // a malfunction; `unavailable` is, because nothing
                            // ran at all.
                            if !scratch.value.isEmpty {
                                Text(scratch.value)
                                    .foregroundStyle(PyLadderPalette.title)
                            }
                            if !scratch.error.isEmpty {
                                Text(scratch.error)
                                    .foregroundStyle(PyLadderPalette.fail)
                            }
                            if !scratch.unavailable.isEmpty {
                                Text(scratch.unavailable)
                                    .foregroundStyle(PyLadderPalette.subtle)
                                    .italic()
                            }
                        }
                        .id(scratch.id)
                    }
                }
                .font(.system(size: 12, weight: .medium, design: .monospaced))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
            }
            .background(RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.editorFill))
            .onChange(of: scratches.count) { _, _ in
                // The newest line is the one just asked for, and a console that
                // does not follow it makes every try a scroll.
                if let last = scratches.last { proxy.scrollTo(last.id, anchor: .bottom) }
            }
        }
    }
}

private struct ApplyConsoleSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
            content
        }
    }
}

/// Typed questions. The mic stays hot in the ratified design; this is the
/// keyboard path, which ships first because it needs no audio stack.
private struct ApplyAskField: View {
    @Binding var question: String
    /// A question is being judged. The judge is a subprocess taking seconds, so
    /// without a visible pending state the field looks like it swallowed the
    /// question — which is exactly how it read before this existed.
    var isAsking: Bool = false
    let onSubmit: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            TextField(isAsking ? "Thinking…" : "Ask a question…", text: $question)
                .textFieldStyle(.plain)
                .font(.system(size: 14, weight: .medium, design: .rounded))
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.editorFill))
                .onSubmit(onSubmit)
                .disabled(isAsking)

            if isAsking {
                ProgressView()
                    .controlSize(.small)
                    .padding(.trailing, 4)
            }
        }
    }
}

// MARK: - Results

/// The verdict, and the only place a score appears.
///
/// Kluger & DeNisi (1996): mid-task evaluative feedback measurably *decreases*
/// performance. A live score also leaks that a constraint exists, so the whole
/// session runs without one and everything lands here at once.
/// One row in the history list.
private struct ApplyHistoryRow: View {
    let summary: ApplySessionSummary
    let isSelected: Bool

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(summary.title)
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                    .lineLimit(1)
                Text(Self.when(summary.startedAt))
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
            }
            Spacer(minLength: 6)
            VStack(alignment: .trailing, spacing: 2) {
                // An unfinished session shows what it was, not a band it never
                // earned. Rendering "Below bar 0.00" for a session that was
                // simply abandoned would read as a score rather than as a
                // session left open.
                Text(summary.finished ? summary.band : "unfinished")
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundStyle(
                        summary.finished ? PyLadderPalette.accent : PyLadderPalette.subtle
                    )
                Text("\(summary.asked)q · \(summary.runs)r · \(Self.spent(summary.duration))")
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(isSelected ? PyLadderPalette.accent.opacity(0.16) : .clear)
        )
        .contentShape(Rectangle())
    }

    /// "Sep 6, 10:42" from an ISO timestamp, degrading to the raw string.
    ///
    /// Stored timestamps come in two shapes -- some with fractional seconds,
    /// some without -- because they were written by different code paths over
    /// time. Both must render, so both formats are tried before giving up.
    static func when(_ iso: String) -> String {
        let parsers: [ISO8601DateFormatter.Options] = [
            [.withInternetDateTime, .withFractionalSeconds],
            [.withInternetDateTime],
        ]
        for options in parsers {
            let parser = ISO8601DateFormatter()
            parser.formatOptions = options
            if let date = parser.date(from: iso) {
                let out = DateFormatter()
                out.dateFormat = "MMM d, HH:mm"
                return out.string(from: date)
            }
        }
        return iso
    }

    static func spent(_ seconds: Double) -> String {
        // Sessions stored before the clock was wired report 0. Saying "0m"
        // would claim they took no time; they were simply never timed.
        guard seconds > 0 else { return "untimed" }
        let whole = Int(seconds)
        return "\(whole / 60)m\(String(format: "%02d", whole % 60))s"
    }
}

/// Results, and every session that produced one.
///
/// The verdict used to live in view state alone, so this screen showed the run
/// just finished and nothing before it -- a receipt, not a record. Sessions
/// were being stored correctly the whole time; nothing ever asked for them
/// back. It now loads history on appear and rescores whichever row is picked.
struct ApplyResultsScreen: View {
    /// The session just finished, when there is one. Shown first, and kept
    /// distinct from history so finishing a session still lands on its verdict
    /// without a round trip.
    let verdict: ApplyVerdict?
    var sidecar: (any Sidecar)?

    @State private var history: [ApplySessionSummary] = []
    @State private var selected: String?
    @State private var loaded: ApplyVerdict?
    @State private var failure: String?
    @State private var isLoading = false

    /// What the detail pane renders: a picked session, else the live one.
    private var shown: ApplyVerdict? { loaded ?? verdict }

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            historyPane
            Divider()
            detailPane
        }
        .task { await loadHistory() }
    }

    private var historyPane: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 4) {
                Text("SESSIONS")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .padding(.horizontal, 10)
                    .padding(.bottom, 4)

                if let failure {
                    Text(failure)
                        .font(.system(size: 11, weight: .medium, design: .rounded))
                        .foregroundStyle(PyLadderPalette.fail)
                        .padding(.horizontal, 10)
                } else if history.isEmpty && !isLoading {
                    Text("No sessions yet.")
                        .font(.system(size: 12, weight: .medium, design: .rounded))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .padding(.horizontal, 10)
                }

                ForEach(history) { summary in
                    ApplyHistoryRow(summary: summary, isSelected: selected == summary.sessionID)
                        .onTapGesture { Task { await open(summary) } }
                }
            }
            .padding(.vertical, 20)
        }
        .frame(width: 260)
    }

    private var detailPane: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Results")
                        .font(.system(size: 22, weight: .heavy, design: .rounded))
                        .foregroundStyle(PyLadderPalette.title)
                    if let problem = shown?.problemID, !problem.isEmpty {
                        // The page named a band and never the thing it was a
                        // band for.
                        Text(problem)
                            .font(.system(size: 12, weight: .medium, design: .monospaced))
                            .foregroundStyle(PyLadderPalette.subtle)
                    }
                }

                if let shown {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(shown.band)
                                .font(.system(size: 34, weight: .heavy, design: .rounded))
                                .foregroundStyle(PyLadderPalette.accent)
                            Text(String(format: "%.2f", shown.composite))
                                .font(.system(size: 20, weight: .semibold, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle)
                        }

                        if shown.provisional {
                            // Named rather than hidden: a session missing an
                            // axis is excluded from the trend, and a number
                            // shown without that caveat reads exactly like a
                            // complete one.
                            Text("Provisional — this session did not exercise every axis.")
                                .font(.system(size: 13, weight: .medium, design: .rounded))
                                .foregroundStyle(PyLadderPalette.subtle)
                        }
                    }

                    ApplyAxisTable(verdict: shown)

                    if !shown.disclosure.isEmpty {
                        ApplyDisclosureTable(entries: shown.disclosure)
                    }

                    if !shown.timeline.isEmpty {
                        ApplyTimelineTable(events: shown.timeline)
                    }
                } else {
                    Text("No session scored yet.")
                        .font(.system(size: 13, weight: .medium, design: .rounded))
                        .foregroundStyle(PyLadderPalette.subtle)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(28)
        }
    }

    private func loadHistory() async {
        guard let sidecar else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            history = try await sidecar.applySessions()
        } catch {
            // Said out loud. An empty list on a failed load is
            // indistinguishable from "you have no sessions", which is the exact
            // false impression this whole change exists to correct.
            failure = "Could not load history: \(error.localizedDescription)"
        }
    }

    private func open(_ summary: ApplySessionSummary) async {
        guard let sidecar else { return }
        selected = summary.sessionID
        do {
            loaded = try await sidecar.applySession(summary.sessionID)
        } catch {
            failure = "Could not open that session: \(error.localizedDescription)"
        }
    }
}

/// The four axes and what each one measured.
///
/// Every number here was already computed and then discarded, so a learner was
/// told "Below bar" with no way to see which axis produced it -- a verdict with
/// no reasons, when all four reasons existed one layer down.
private struct ApplyAxisTable: View {
    let verdict: ApplyVerdict

    /// Fixed order and fixed names. Reading them off a dictionary would reorder
    /// the table between sessions, and an axis missing from `axes` must still
    /// appear -- as undefined, which is the informative case.
    private static let axes: [(key: String, name: String)] = [
        ("A1", "Ambiguity resolved"),
        ("A2", "Question depth"),
        ("A3", "Decisive questions"),
        ("A5", "Recovery after failure"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("AXES")
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)

            ForEach(Self.axes, id: \.key) { axis in
                HStack(spacing: 12) {
                    Text(axis.key)
                        .font(.system(size: 12, weight: .bold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .frame(width: 26, alignment: .leading)

                    Text(axis.name)
                        .font(.system(size: 13, weight: .medium, design: .rounded))
                        .foregroundStyle(PyLadderPalette.title)
                        .frame(width: 190, alignment: .leading)

                    if let score = verdict.axes[axis.key] {
                        Text(String(format: "%.2f", score))
                            .font(.system(size: 13, weight: .semibold, design: .monospaced))
                            .foregroundStyle(PyLadderPalette.title)
                            .frame(width: 46, alignment: .trailing)

                        // A bar, because four numbers in a column are hard to
                        // compare and the point of the table is which axis is
                        // the weak one. Fixed width rather than greedy: a bar
                        // stretched across the whole window made 0.00 and 1.00
                        // look alike at a glance.
                        ZStack(alignment: .leading) {
                            Capsule()
                                .fill(PyLadderPalette.subtle.opacity(0.18))
                                .frame(width: 160, height: 6)
                            Capsule()
                                .fill(PyLadderPalette.accent)
                                .frame(width: 160 * max(0, min(1, score)), height: 6)
                        }
                    } else {
                        // Undefined is not zero, and must not render as a bar
                        // at the far left -- that reads as the worst possible
                        // score for an axis that was never measured.
                        Text("not scored")
                            .font(.system(size: 12, weight: .medium, design: .rounded))
                            .foregroundStyle(PyLadderPalette.subtle)
                            .italic()
                            .frame(width: 206, alignment: .leading)
                    }

                    // Why. A bare 0.00 is indistinguishable from a bug, and
                    // "not scored" reads as broken rather than as an axis the
                    // session gave nothing to measure.
                    Text(verdict.axisNotes[axis.key] ?? "")
                        .font(.system(size: 12, weight: .medium, design: .rounded))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .fixedSize(horizontal: false, vertical: true)

                    Spacer(minLength: 0)
                }
            }
        }
    }
}

/// What the problem withheld, and whether you found it.
///
/// The reason a session teaches anything. A verdict naming a band and nothing
/// else says the learner did badly; this says what they missed -- and for a
/// session with no questions, these rows ARE the lesson, since every axis that
/// scored zero scored zero for the same reason.
///
/// Shown only after submit. Naming a constraint mid-session would answer the
/// question the session exists to make them ask.
private struct ApplyDisclosureTable: View {
    let entries: [ApplyDisclosure]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("WHAT WAS WITHHELD")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                Text("\(entries.filter(\.found).count) of \(entries.count) found")
                    .font(.system(size: 10, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
            }

            ForEach(entries) { entry in
                HStack(alignment: .top, spacing: 10) {
                    Text(entry.found ? "✓" : "○")
                        .font(.system(size: 12, weight: .bold, design: .monospaced))
                        .foregroundStyle(
                            entry.found ? PyLadderPalette.pass : PyLadderPalette.subtle
                        )
                        .frame(width: 14)

                    VStack(alignment: .leading, spacing: 2) {
                        Text(entry.reveal.isEmpty ? entry.key : entry.reveal)
                            .font(.system(size: 13, weight: .medium, design: .rounded))
                            .foregroundStyle(
                                entry.found ? PyLadderPalette.title
                                    : PyLadderPalette.title.opacity(0.75)
                            )
                            .fixedSize(horizontal: false, vertical: true)

                        HStack(spacing: 8) {
                            if entry.critical {
                                // Critical constraints decide whether the
                                // session was solvable by reasoning at all, so
                                // they are marked rather than left to blend in.
                                Text("critical")
                                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                                    .foregroundStyle(PyLadderPalette.fail)
                            }
                            Text(entry.key)
                                .font(.system(size: 10, weight: .medium, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle)
                        }
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }
}

/// What happened, in the order it happened.
///
/// The ordering is the readable part. Asking two questions before writing any
/// code and asking them after four failed runs are opposite conduct with
/// identical totals, and only a timeline tells them apart.
private struct ApplyTimelineTable: View {
    let events: [ApplyTimelineEvent]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("TIMELINE")
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)

            ForEach(events) { event in
                HStack(alignment: .top, spacing: 12) {
                    Text(Self.stamp(event.t))
                        .font(.system(size: 12, weight: .medium, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .frame(width: 46, alignment: .trailing)

                    Text(event.kind == "question" ? "?" : "▶")
                        .font(.system(size: 12, weight: .bold, design: .monospaced))
                        .foregroundStyle(
                            event.kind == "question"
                                ? PyLadderPalette.accent : PyLadderPalette.subtle
                        )
                        .frame(width: 14)

                    if event.kind == "question" {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(event.text)
                                .font(.system(size: 13, weight: .medium, design: .rounded))
                                .foregroundStyle(PyLadderPalette.title)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(Self.outcome(for: event))
                                .font(.system(size: 11, weight: .medium, design: .rounded))
                                .foregroundStyle(Self.outcomeColor(for: event))
                        }
                    } else {
                        Text(Self.runLabel(for: event))
                            .font(.system(size: 13, weight: .medium, design: .monospaced))
                            .foregroundStyle(
                                event.blocked ? PyLadderPalette.fail
                                    : (event.passed == event.total && event.total > 0
                                        ? PyLadderPalette.pass : PyLadderPalette.title)
                            )
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }

    static func stamp(_ seconds: Double) -> String {
        let whole = max(0, Int(seconds.rounded()))
        return String(format: "%d:%02d", whole / 60, whole % 60)
    }

    static func runLabel(for event: ApplyTimelineEvent) -> String {
        // A run that never compiled reached no check. Showing 0/0 would read as
        // a clean sweep, which is the same confusion that once displayed
        // "every check passed" for a SyntaxError.
        if event.blocked { return "did not run" }
        return "\(event.passed)/\(event.total) passed"
    }

    static func outcome(for event: ApplyTimelineEvent) -> String {
        if event.matched == "red_herring" { return "not constrained here" }
        if !event.matched.isEmpty { return "revealed \(event.matched)" }
        switch event.detail {
        case "prompt": return "answered from the problem statement"
        case "stuck":  return "hint"
        case "sweep":  return "too broad to answer"
        default:       return "nothing to reveal"
        }
    }

    static func outcomeColor(for event: ApplyTimelineEvent) -> Color {
        if !event.matched.isEmpty && event.matched != "red_herring" {
            return PyLadderPalette.pass
        }
        return PyLadderPalette.subtle
    }
}
