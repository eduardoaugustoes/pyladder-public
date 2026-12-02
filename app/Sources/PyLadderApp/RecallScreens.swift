import PyLadderKit
import SwiftUI

/// RECALL's three lenses: Practice, Decks, Progress.
///
/// Every value drawn here comes from `RecallSession`, which lives in
/// `PyLadderKit` and is tested. `PyLadderApp` is an `executableTarget` with no
/// test target, so nothing in this file can be asserted directly — which is
/// exactly why the discipline lives one layer down: **an answer the session
/// does not hold cannot be drawn here, whatever this file does.** Before
/// `reveal()`, `session.reveal` is nil and the card in `.asking` has no field
/// able to carry a back or a correct index.

// MARK: - Practice

/// The review loop: a front, a reveal, and four ratings.
struct RecallPracticeScreen: View {
    @State private var session: RecallSession

    /// The tag this drill is scoped to, kept for the header — the session holds
    /// it too, but a view reading it back through the session would show the
    /// filter only once a card had loaded.
    private let tag: String?

    /// Called once a pre-read card (E13) is rated or skipped; nil otherwise.
    private let onFinished: (() -> Void)?

    init(recallService: any RecallService, deck: String? = nil, tag: String? = nil) {
        _session = State(wrappedValue: RecallSession(recallService: recallService, deck: deck, tag: tag))
        self.tag = tag
        self.onFinished = nil
    }

    /// The predict card a concept serves before its first atom (engine item
    /// E13): the same card, answer and rating as a review, then back to the drill.
    init(recallService: any RecallService, preRead card: RecallCard, onFinished: @escaping () -> Void) {
        _session = State(wrappedValue: RecallSession(recallService: recallService, preRead: card))
        self.tag = nil
        self.onFinished = onFinished
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            header

            switch session.phase {
            case .idle, .loading:
                loading
            case .asking(let card):
                card_(card, answered: false)
            case .revealed(let card):
                card_(card, answered: true)
            case .caughtUp:
                caughtUp
            case .failed(let message):
                failure(message)
            }

            Spacer(minLength: 0)
        }
        .padding(28)
        .frame(maxWidth: .infinity, alignment: .leading)
        .task {
            // Only on first appearance: re-entering the lens mid-card would
            // otherwise throw away the card in view and pull another.
            if session.phase == .idle { await session.loadNext() }
        }
        .onChange(of: session.phase) { _, phase in
            if session.isPreRead, phase == .caughtUp { onFinished?() }
        }
    }

    /// Where the learner is, before what they are being asked.
    ///
    /// The first build opened straight onto a question with no frame around it,
    /// so a review read as a stray card rather than a session in progress. This
    /// is APPLY's live strip in RECALL's terms — same cells, same weights, same
    /// vocabulary — because two subjects that state their progress differently
    /// look like two applications.
    private var header: some View {
        HStack(spacing: 26) {
            if session.isPreRead {
                // Not a review session: one prediction before the first atom.
                cell("BEFORE YOU WRITE", "PREDICT")
            } else {
                cell("DUE", "\(session.remaining)")
                cell(tag == nil ? "DECK" : "TAG", tag ?? deckLabel)
            }
            cell("STEP", stepLabel)
            Spacer()
        }
    }

    private var deckLabel: String {
        switch session.phase {
        case .asking(let card), .revealed(let card): card.deck
        default: "—"
        }
    }

    /// Which half of the loop the learner is in. Named rather than implied: the
    /// difference between "answer this" and "grade yourself" is the whole
    /// interaction, and a card alone does not say which one is being asked for.
    private var stepLabel: String {
        switch session.phase {
        case .asking: "RECALL"
        case .revealed: "RATE"
        case .caughtUp: "DONE"
        case .failed: "ERROR"
        case .idle, .loading: "…"
        }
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

    private var loading: some View {
        Text("Finding the next card…")
            .font(.system(size: 15))
            .foregroundStyle(PyLadderPalette.subtle)
    }

    /// One card. `answered` decides whether the withheld half is on screen —
    /// it is driven by the phase, never by a local flag, so there is no way for
    /// this view to show an answer the session has not released.
    @ViewBuilder
    private func card_(_ card: RecallCard, answered: Bool) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            if !card.tags.isEmpty {
                Text(card.tags.joined(separator: " · ").uppercased())
                    .font(.system(size: 10, weight: .heavy, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .kerning(1.2)
            }

            Text(card.front)
                .font(.system(size: 21, weight: .medium))
                .foregroundStyle(PyLadderPalette.title)
                .fixedSize(horizontal: false, vertical: true)

            if card.isThreeWay {
                threeWayRuns(card, answered: answered)
            }

            if !card.options.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    // `session.order` is the shuffled order: position on screen
                    // → authored index. Rows carry the authored index, so the
                    // pick and the marking never depend on where a row landed.
                    ForEach(Array(session.order.enumerated()), id: \.element) { position, index in
                        optionRow(card.options[index], index: index, position: position,
                                  answered: answered)
                    }
                }
            }

            if answered, let reveal = session.reveal {
                if !card.options.isEmpty {
                    verdict(reveal)
                }
                revealBlock(reveal, withWhy: card.options.isEmpty)
            }

            if answered {
                ratingRow
            } else if card.isThreeWay {
                HStack(spacing: 10) {
                    Button("Check") {
                        Task { await session.check() }
                    }
                    .keyboardShortcut(.return, modifiers: [.command])
                    .buttonStyle(.borderedProminent)
                    .tint(PyLadderPalette.accent)
                    // Recorded as no answer, as a pick card's "show answer" is.
                    Button("Don't know — show answer") {
                        Task { await session.reveal() }
                    }
                    .buttonStyle(.bordered)
                }
            } else if card.options.isEmpty {
                Button("Reveal") {
                    Task { await session.reveal() }
                }
                .keyboardShortcut(.space, modifiers: [])
                .buttonStyle(.borderedProminent)
                .tint(PyLadderPalette.accent)
            } else {
                // For when no option is a real guess. Recorded as no pick, so
                // it does not count against accuracy as a wrong answer.
                Button("Don't know — show answer") {
                    Task { await session.reveal() }
                }
                .keyboardShortcut(.space, modifiers: [])
                .buttonStyle(.bordered)
            }
        }
        .padding(22)
        .background(PyLadderPalette.card, in: RoundedRectangle(cornerRadius: 14))
    }

    /// A three-way card's programs (E11), each with the field its output is
    /// typed into. Once revealed, each shows what it really printed, marked
    /// by the sidecar's verdict on what was typed.
    @ViewBuilder
    private func threeWayRuns(_ card: RecallCard, answered: Bool) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            ForEach(card.runs) { run in
                VStack(alignment: .leading, spacing: 6) {
                    Text(run.label.uppercased())
                        .font(.system(size: 10, weight: .heavy, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .kerning(1.2)
                    Text(run.code)
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.title)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(PyLadderPalette.subtle.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))
                    if answered, let reveal = session.reveal {
                        threeWayResult(run, reveal: reveal)
                    } else {
                        TextField("What \(run.label) prints", text: Binding(
                            get: { session.typed[run.field] ?? "" },
                            set: { session.typed[run.field] = $0 }
                        ), axis: .vertical)
                        .font(.system(size: 13, design: .monospaced))
                        .textFieldStyle(.roundedBorder)
                    }
                }
            }
        }
    }

    private func threeWayResult(_ run: RecallRun, reveal: RecallReveal) -> some View {
        let right = reveal.fieldCorrect?[run.field]
        let typed = session.checked?[run.field]
        return VStack(alignment: .leading, spacing: 4) {
            if let typed {
                HStack(spacing: 6) {
                    Image(systemName: right == true ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .foregroundStyle(right == true ? PyLadderPalette.pass : PyLadderPalette.fail)
                    Text("You: \(typed)")
                        .font(.system(size: 13, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.title)
                }
            }
            Text("Prints: \(reveal.results?[run.field] ?? "?")")
                .font(.system(size: 13, weight: .semibold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.title)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    /// An option: a button while asking, a marked result once answered.
    ///
    /// After the reveal each row carries its own explanation, so "why not this
    /// one" sits next to the option it is about instead of in a list below.
    @ViewBuilder
    private func optionRow(_ option: String, index: Int, position: Int, answered: Bool) -> some View {
        let isCorrect = answered && session.reveal?.answer == index
        let isPicked = session.chosen == index
        let whys = answered ? session.reveal?.why ?? [] : []
        let why = whys.indices.contains(index) ? whys[index] : nil
        let key = KeyEquivalent(Character(String(position + 1)))

        Button {
            Task { await session.choose(index) }
        } label: {
            HStack(alignment: .top, spacing: 10) {
                Text("\(position + 1)")
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .frame(width: 14)
                    .padding(.top, 2)
                Image(systemName: optionIcon(correct: isCorrect, picked: isPicked, answered: answered))
                    .foregroundStyle(optionTint(correct: isCorrect, picked: isPicked, answered: answered))
                VStack(alignment: .leading, spacing: 4) {
                    Text(option)
                        .font(.system(size: 15))
                        .foregroundStyle(PyLadderPalette.title)
                        .fixedSize(horizontal: false, vertical: true)
                    if let why {
                        Text(why)
                            .font(.system(size: 13))
                            .foregroundStyle(PyLadderPalette.subtle)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 8)
            .padding(.horizontal, 10)
            .contentShape(Rectangle())
            .background(
                RoundedRectangle(cornerRadius: 8)
                    .fill(optionFill(correct: isCorrect, picked: isPicked, answered: answered))
            )
        }
        .buttonStyle(.plain)
        .disabled(answered)
        .keyboardShortcut(key, modifiers: [])
    }

    private func optionIcon(correct: Bool, picked: Bool, answered: Bool) -> String {
        if correct { return "checkmark.circle.fill" }
        if answered && picked { return "xmark.circle.fill" }
        return "circle"
    }

    private func optionTint(correct: Bool, picked: Bool, answered: Bool) -> Color {
        if correct { return PyLadderPalette.pass }
        if answered && picked { return PyLadderPalette.fail }
        return PyLadderPalette.subtle
    }

    private func optionFill(correct: Bool, picked: Bool, answered: Bool) -> Color {
        if correct { return PyLadderPalette.pass.opacity(0.12) }
        if answered && picked { return PyLadderPalette.fail.opacity(0.12) }
        return PyLadderPalette.subtle.opacity(0.06)
    }

    /// One line saying how the pick went, so the colours are not the only signal.
    private func verdict(_ reveal: RecallReveal) -> some View {
        let text: String
        let color: Color
        switch session.chosen {
        case nil:
            text = "No pick — the right answer is marked."
            color = PyLadderPalette.subtle
        case let pick where pick == reveal.answer:
            text = "Right."
            color = PyLadderPalette.pass
        default:
            text = "Not this one — the right answer is marked."
            color = PyLadderPalette.fail
        }
        return Text(text)
            .font(.system(size: 14, weight: .semibold))
            .foregroundStyle(color)
    }

    private func revealBlock(_ reveal: RecallReveal, withWhy: Bool) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Divider()
            Text(reveal.back)
                .font(.system(size: 16))
                .foregroundStyle(PyLadderPalette.title)
                .fixedSize(horizontal: false, vertical: true)
            if withWhy {
                ForEach(reveal.why, id: \.self) { why in
                    Text("— \(why)")
                        .font(.system(size: 14))
                        .foregroundStyle(PyLadderPalette.subtle)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let note = reveal.note {
                Text(note)
                    .font(.system(size: 12).italic())
                    .foregroundStyle(PyLadderPalette.subtle)
            }
        }
    }

    /// All four ratings. The first input shape in this app that can send them:
    /// a typing drill is binary and emits only 3 and 1.
    private var ratingRow: some View {
        VStack(alignment: .leading, spacing: 8) {
            // The question the buttons are answering. Four unlabelled colours
            // are a guess about what is being asked; self-rating only works if
            // the learner knows they are rating their own recall, not the card.
            Text("HOW WELL DID YOU RECALL IT?")
                .font(.system(size: 10, weight: .heavy, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
                .kerning(1.2)

            HStack(spacing: 10) {
                ForEach(RecallRating.allCases, id: \.self) { rating in
                    Button(rating.label) {
                        Task { await session.rate(rating) }
                    }
                    .buttonStyle(.bordered)
                    .tint(tint(for: rating))
                }
            }
        }
    }

    private func tint(for rating: RecallRating) -> Color {
        switch rating {
        case .again: PyLadderPalette.fail
        case .hard: PyLadderPalette.streak
        case .good: PyLadderPalette.accent
        case .easy: PyLadderPalette.pass
        }
    }

    private var caughtUp: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Nothing due.")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(PyLadderPalette.title)
            Text(
                tag.map { "Every card tagged \($0) is scheduled further out." }
                ?? "Every card in this deck is scheduled further out. "
                   + "Come back when one falls due."
            )
            .font(.system(size: 14))
            .foregroundStyle(PyLadderPalette.subtle)
            .fixedSize(horizontal: false, vertical: true)
            Button("Check again") { Task { await session.loadNext() } }
                .buttonStyle(.bordered)
        }
    }

    /// Named, not swallowed: "nothing due" and "the sidecar failed" are
    /// different facts and the screen must not show the first when it means
    /// the second.
    private func failure(_ message: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Could not load a card.")
                .font(.system(size: 16, weight: .semibold))
                .foregroundStyle(PyLadderPalette.fail)
            Text(message)
                .font(.system(size: 12, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
            if let onFinished {
                // A pre-read has no queue to retry; the drill must not be blocked.
                Button("Skip to the exercise", action: onFinished)
                    .buttonStyle(.bordered)
            } else {
                Button("Try again") { Task { await session.loadNext() } }
                    .buttonStyle(.bordered)
            }
        }
    }
}

// MARK: - Decks

/// What each deck holds, and how much of it is owed.
struct RecallDecksScreen: View {
    let recallService: any RecallService
    /// Start a drill on one tag. The shell owns where that goes.
    var onDrill: ((String) -> Void)?
    @State private var decks: [RecallDeckSummary] = []
    @State private var failure: String?
    /// The tag list is truncated until asked for. 35 rows is a wall; the eight
    /// that owe most are the decision, and the rest is reference.
    @State private var showAllTags = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let failure {
                    Text(failure)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.fail)
                }

                ForEach(decks) { deck in
                    deckCard(deck)
                }

                if decks.isEmpty && failure == nil {
                    Text("No decks yet.")
                        .font(.system(size: 14))
                        .foregroundStyle(PyLadderPalette.subtle)
                }
            }
            .padding(28)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task {
            do { decks = try await recallService.recallDecks() } catch {
                failure = String(describing: error)
            }
        }
    }

    /// A deck as a titled group, following the Problems picker: the heading
    /// sits OUTSIDE the card in small monospaced caps with its count opposite,
    /// and the card holds only content. Free-floating boxes with their own
    /// large titles are what made this lens look like a different application.
    private func deckCard(_ deck: RecallDeckSummary) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline) {
                Text(deck.title.uppercased())
                    .font(.system(size: 10, weight: .heavy, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .kerning(1.2)
                Spacer()
                Text("\(deck.cards - deck.due) / \(deck.cards)")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
            }
            .padding(.bottom, 8)

            // Coverage by tag is what shows a subject studied unevenly, which
            // is the reason this lens exists rather than a single Start button.
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 26) {
                    statCell("DUE", "\(deck.due)")
                    statCell("CARDS", "\(deck.cards)")
                    statCell("TAGS", "\(deck.tags.count)")
                    Spacer()
                }
                if !deck.tags.isEmpty {
                    Divider().overlay(PyLadderPalette.bgTop.opacity(0.6))
                    // Ordered by what each tag OWES, not alphabetically: with
                    // 35 tags the first question is "where is the work", and an
                    // alphabet makes the learner read all of it to find out.
                    ForEach(deck.tagsByDebt.prefix(showAllTags ? .max : 8), id: \.tag) { row in
                        tagRow(row)
                    }
                    if deck.tagsByDebt.count > 8 {
                        Button(showAllTags
                               ? "Show fewer"
                               : "Show all \(deck.tagsByDebt.count) tags") {
                            showAllTags.toggle()
                        }
                        .buttonStyle(.plain)
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.accent)
                    }
                }
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.card))
        }
    }

    /// One tag: what it holds, what it owes, and a way to act on it.
    ///
    /// The drill button appears only when something is due. A button that
    /// starts a session and immediately reports "caught up" teaches the learner
    /// to distrust the button, so the lens declines to offer it.
    private func tagRow(_ row: (tag: String, cards: Int, due: Int)) -> some View {
        HStack(spacing: 12) {
            Text(row.tag)
                .font(.system(size: 13, design: .monospaced))
                .foregroundStyle(PyLadderPalette.title)
            Text("\(row.cards)")
                .font(.system(size: 11, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))

            Spacer(minLength: 8)

            Text(row.due == 0 ? "clear" : "\(row.due) due")
                .font(.system(size: 11, weight: .bold, design: .monospaced))
                .foregroundStyle(row.due == 0 ? PyLadderPalette.pass : PyLadderPalette.accent)
                .frame(width: 58, alignment: .trailing)

            if row.due > 0, let onDrill {
                Button("Drill") { onDrill(row.tag) }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .tint(PyLadderPalette.accent)
            } else {
                // Holds the column so the rows above and below a cleared tag do
                // not jog sideways where its button would have been.
                Color.clear.frame(width: 52, height: 1)
            }
        }
    }

    private func statCell(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.system(size: 10, weight: .bold, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
            Text(value)
                .font(.system(size: 18, weight: .heavy, design: .monospaced))
                .foregroundStyle(PyLadderPalette.title)
        }
    }
}

/// How much of a deck is scheduled out — one bar rather than a number twice.
private struct ScheduledBar: View {
    let scheduled: Int
    let total: Int

    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(PyLadderPalette.bgTop.opacity(0.8))
                Capsule()
                    .fill(PyLadderPalette.accent)
                    .frame(width: geometry.size.width * fraction)
            }
        }
        .frame(height: 6)
    }

    private var fraction: CGFloat {
        total > 0 ? CGFloat(scheduled) / CGFloat(total) : 0
    }
}

/// Lay subviews left to right, starting a new line when the next one would not
/// fit. The wrapping behaviour `HStack` does not have and SwiftUI ships no
/// primitive for.
private struct WrappingRows: Layout {
    var spacing: CGFloat = 6
    var lineSpacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var x: CGFloat = 0
        var y: CGFloat = 0
        var lineHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if x > 0, x + size.width > maxWidth {
                x = 0
                y += lineHeight + lineSpacing
                lineHeight = 0
            }
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
        return CGSize(width: maxWidth == .infinity ? x : maxWidth, height: y + lineHeight)
    }

    func placeSubviews(
        in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()
    ) {
        var x = bounds.minX
        var y = bounds.minY
        var lineHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if x > bounds.minX, x + size.width > bounds.maxX {
                x = bounds.minX
                y += lineHeight + lineSpacing
                lineHeight = 0
            }
            subview.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
    }
}

// MARK: - Progress

/// Deliberately thin for now: the FSRS picture is S6, and reusing the
/// Stability and Constellation lenses is most of it. Shipping a placeholder
/// that says so beats shipping a chart of nothing.
struct RecallProgressScreen: View {
    let recallService: any RecallService
    @State private var decks: [RecallDeckSummary] = []
    @State private var history: RecallHistory = .empty

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                ForEach(decks) { deck in
                    VStack(alignment: .leading, spacing: 0) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(deck.title.uppercased())
                                .font(.system(size: 10, weight: .heavy, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle)
                                .kerning(1.2)
                            Spacer()
                            Text("\(deck.cards - deck.due) / \(deck.cards)")
                                .font(.system(size: 10, weight: .bold, design: .monospaced))
                                .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                        }
                        .padding(.bottom, 8)

                        VStack(alignment: .leading, spacing: 12) {
                            ScheduledBar(
                                scheduled: deck.cards - deck.due, total: deck.cards
                            )
                            Text(
                                "\(deck.cards - deck.due) of \(deck.cards) cards are "
                                + "scheduled beyond today. Retention curves land with the "
                                + "FSRS lens."
                            )
                            .font(.system(size: 12))
                            .foregroundStyle(PyLadderPalette.subtle)
                            .fixedSize(horizontal: false, vertical: true)
                            accuracyLine(deck.deck)
                        }
                        .padding(16)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(
                            RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.card)
                        )
                    }
                }

                if decks.isEmpty {
                    Text("No decks yet.")
                        .font(.system(size: 14))
                        .foregroundStyle(PyLadderPalette.subtle)
                }

                if !history.answers.isEmpty {
                    recentAnswers
                }
            }
            .padding(28)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task {
            decks = (try? await recallService.recallDecks()) ?? []
            history = (try? await recallService.recallHistory()) ?? .empty
        }
    }

    /// How often a clicked answer was right. Says so plainly before the first
    /// click, rather than showing 0%.
    @ViewBuilder
    private func accuracyLine(_ deck: String) -> some View {
        let tally = history.decks.first { $0.deck == deck }
        if let tally, let accuracy = tally.accuracy {
            Text("\(Int((accuracy * 100).rounded()))% right — \(tally.correct) of \(tally.answered) clicked answers.")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(PyLadderPalette.title)
        } else {
            Text("No clicked answers yet.")
                .font(.system(size: 12))
                .foregroundStyle(PyLadderPalette.subtle)
        }
    }

    /// The latest clicks, newest first: the question, the pick, and the right
    /// answer when the pick was wrong.
    private var recentAnswers: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("RECENT ANSWERS")
                .font(.system(size: 10, weight: .heavy, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
                .kerning(1.2)
                .padding(.bottom, 8)

            VStack(alignment: .leading, spacing: 12) {
                ForEach(history.answers.prefix(50)) { answer in
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: answer.correct ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(answer.correct ? PyLadderPalette.pass : PyLadderPalette.fail)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(answer.front)
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(PyLadderPalette.title)
                                .fixedSize(horizontal: false, vertical: true)
                            Text("Picked: \(answer.chosen)")
                                .font(.system(size: 12))
                                .foregroundStyle(PyLadderPalette.subtle)
                            if !answer.correct, let right = answer.right {
                                Text("Right: \(right)")
                                    .font(.system(size: 12))
                                    .foregroundStyle(PyLadderPalette.pass)
                            }
                        }
                        Spacer(minLength: 0)
                        Text(answer.ts.prefix(10))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundStyle(PyLadderPalette.subtle)
                    }
                }
            }
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.card))
        }
    }
}
