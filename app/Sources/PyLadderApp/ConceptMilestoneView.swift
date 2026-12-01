import PyLadderKit
import SwiftUI

/// The milestone cards — entering a new idea, and finishing one.
///
/// The trainer serves atoms and never says what they are *for*. 61 of the 71
/// currently-unlocked atoms have no lesson that so much as names them, so a new
/// idea arrives cold and leaves no record. These two cards are the fix: an
/// **entry briefing** that answers *"why do we have this?"* before the first
/// atom of a concept, and a **mastery award** that marks the idea as owned.
///
/// Both are once-ever — the sidecar enforces it in its schema — so they are
/// worth interrupting for. Everything shown is authored in
/// `curriculum/concepts.json`; this view composes no copy.
struct ConceptMilestoneView: View {
    let milestone: ConceptMilestone
    let onContinue: () -> Void

    @State private var appeared = false
    @State private var answered: [String: Int] = [:]

    var body: some View {
        ZStack {
            // A scrim, not a background: the drill stays visible underneath, so
            // the card reads as something that arrived rather than a screen the
            // learner navigated to.
            Rectangle()
                .fill(.ultraThinMaterial)
                .ignoresSafeArea()
                .opacity(appeared ? 1 : 0)

            ScrollView {
                VStack(spacing: 0) {
                    crest
                    headline
                    if milestone.isEntry { entryBody } else { awardBody }
                    continueButton
                }
                .frame(maxWidth: 620)
                .padding(.vertical, 40)
                .padding(.horizontal, 34)
                .background(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .fill(MilestonePalette.card)
                        .shadow(color: .black.opacity(0.28), radius: 34, y: 14)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 22, style: .continuous)
                        .strokeBorder(tint.opacity(0.30), lineWidth: 1)
                )
                .padding(40)
                .scaleEffect(appeared ? 1 : 0.96)
                .opacity(appeared ? 1 : 0)
            }
        }
        .onAppear {
            withAnimation(.spring(response: 0.42, dampingFraction: 0.82)) {
                appeared = true
            }
        }
    }

    private var tint: Color {
        milestone.isEntry ? MilestonePalette.entry : MilestonePalette.award
    }

    // MARK: - Crest

    private var crest: some View {
        ZStack {
            Circle()
                .fill(tint.opacity(0.14))
                .frame(width: 88, height: 88)
            Circle()
                .strokeBorder(tint.opacity(0.45), lineWidth: 1.5)
                .frame(width: 88, height: 88)
            Image(systemName: milestone.isEntry ? "sparkles" : "laurel.leading")
                .font(.system(size: 38, weight: .medium))
                .foregroundStyle(tint)
                .symbolEffect(.bounce, value: appeared)
        }
        .padding(.bottom, 18)
    }

    private var headline: some View {
        VStack(spacing: 8) {
            Text(milestone.isEntry ? "NEW CONCEPT" : "MILESTONE EARNED")
                .font(.system(size: 10.5, weight: .heavy, design: .rounded))
                .tracking(1.6)
                .foregroundStyle(tint)
            Text(milestone.headline)
                .font(.system(size: 25, weight: .bold, design: .rounded))
                .foregroundStyle(.primary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.bottom, 20)
    }

    // MARK: - Entry briefing

    private var entryBody: some View {
        VStack(alignment: .leading, spacing: 22) {
            // The "why" is the whole point of the card and gets the emphasis.
            Text(milestone.why)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.primary.opacity(0.92))
                .fixedSize(horizontal: false, vertical: true)
                .padding(16)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(tint.opacity(0.10))
                )

            ForEach(milestone.sections) { section in
                VStack(alignment: .leading, spacing: 8) {
                    Text(section.heading)
                        .font(.system(size: 14, weight: .semibold, design: .rounded))
                    Text(section.body)
                        .font(.system(size: 13.5))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if !section.code.isEmpty {
                        Text(section.code)
                            .font(.system(size: 12.5, design: .monospaced))
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(
                                RoundedRectangle(cornerRadius: 9, style: .continuous)
                                    .fill(MilestonePalette.code)
                            )
                    }
                }
            }

            if let contrast = milestone.pythonContrast {
                contrastBlock(PythonContrast.heading, code: contrast.python, falseFriend: contrast.falseFriend)
            }

            if let contrast = milestone.phpContrast {
                contrastBlock(PhpContrast.heading, code: contrast.php, falseFriend: contrast.falseFriend)
            }

            ForEach(milestone.questions) { question in
                questionCard(question)
            }

            if !milestone.sourceLabel.isEmpty {
                sourceLink
            }
        }
        .padding(.bottom, 26)
    }

    /// The closest Python (or, for a Hack concept, PHP) idea and its trap,
    /// taught once here (spec §6 step 1). Laid out like a section, so it reads
    /// as part of the briefing.
    private func contrastBlock(_ heading: String, code: String, falseFriend: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(heading)
                .font(.system(size: 14, weight: .semibold, design: .rounded))
            Text(code)
                .font(.system(size: 12.5, design: .monospaced))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .fill(MilestonePalette.code)
                )
            (Text(PythonContrast.falseFriendLabel + ": ")
                .fontWeight(.semibold)
                .foregroundColor(PyLadderPalette.fail)
             + Text(falseFriend))
                .font(.system(size: 13.5))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    /// A check question with per-option feedback. Answering is optional — the
    /// continue button never gates on it, because a briefing that traps the
    /// learner is a quiz, not a briefing.
    private func questionCard(_ question: ConceptQuestion) -> some View {
        let picked = answered[question.id]
        return VStack(alignment: .leading, spacing: 9) {
            Text(question.question)
                .font(.system(size: 13.5, weight: .semibold, design: .rounded))
            ForEach(Array(question.options.enumerated()), id: \.offset) { index, option in
                Button {
                    withAnimation(.easeOut(duration: 0.18)) { answered[question.id] = index }
                } label: {
                    HStack(spacing: 9) {
                        Image(systemName: symbol(for: index, picked: picked, answer: question.answer))
                            .font(.system(size: 13))
                            .foregroundStyle(colour(for: index, picked: picked, answer: question.answer))
                        Text(option)
                            .font(.system(size: 13, design: .monospaced))
                            .foregroundStyle(.primary)
                        Spacer(minLength: 0)
                    }
                    .padding(.vertical, 9).padding(.horizontal, 12)
                    .background(
                        RoundedRectangle(cornerRadius: 9, style: .continuous)
                            .fill(colour(for: index, picked: picked, answer: question.answer)
                                .opacity(picked == nil ? 0.05 : 0.12))
                    )
                }
                .buttonStyle(.plain)
            }
            if let picked, picked < question.why.count {
                Text(question.why[picked])
                    .font(.system(size: 12.5))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 2)
                    .transition(.opacity)
            }
        }
        .padding(15)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(MilestonePalette.inset)
        )
    }

    private func symbol(for index: Int, picked: Int?, answer: Int) -> String {
        guard let picked else { return "circle" }
        if index == answer { return "checkmark.circle.fill" }
        return index == picked ? "xmark.circle.fill" : "circle"
    }

    private func colour(for index: Int, picked: Int?, answer: Int) -> Color {
        guard let picked else { return .secondary }
        if index == answer { return MilestonePalette.correct }
        return index == picked ? MilestonePalette.wrong : .secondary
    }

    private var sourceLink: some View {
        HStack(spacing: 7) {
            Image(systemName: "book")
                .font(.system(size: 12))
            if let url = URL(string: milestone.sourceURL), milestone.sourceURL.hasPrefix("http") {
                Link(milestone.sourceLabel, destination: url)
                    .font(.system(size: 12.5, weight: .medium))
            } else {
                Text(milestone.sourceLabel).font(.system(size: 12.5, weight: .medium))
            }
        }
        .foregroundStyle(tint)
    }

    // MARK: - Mastery award

    private var awardBody: some View {
        VStack(spacing: 18) {
            Text(milestone.earned)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.primary.opacity(0.92))
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            if !milestone.unlocks.isEmpty {
                VStack(spacing: 9) {
                    Text("THIS OPENS")
                        .font(.system(size: 9.5, weight: .heavy, design: .rounded))
                        .tracking(1.4)
                        .foregroundStyle(.secondary)
                    // A wrap-friendly row: unlock names are authored copy and can
                    // be long, so they must not force horizontal scrolling.
                    FlowRow(spacing: 8) {
                        ForEach(milestone.unlocks, id: \.self) { unlock in
                            Text(unlock)
                                .font(.system(size: 12, weight: .medium, design: .rounded))
                                .padding(.vertical, 6).padding(.horizontal, 12)
                                .background(Capsule().fill(tint.opacity(0.16)))
                                .foregroundStyle(tint)
                        }
                    }
                }
                .padding(.top, 4)
            }
        }
        .padding(.bottom, 28)
    }

    private var continueButton: some View {
        Button(action: onContinue) {
            Text(milestone.isEntry ? "Start drilling  ⌘↵" : "Continue  ⌘↵")
                .font(.system(size: 15, weight: .bold, design: .rounded))
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .background(
                    RoundedRectangle(cornerRadius: 11, style: .continuous)
                        .fill(tint)
                )
                .foregroundStyle(.white)
        }
        .buttonStyle(.plain)
        .keyboardShortcut(.return, modifiers: .command)
    }
}

/// A wrapping horizontal stack. Unlock chips are authored strings of unknown
/// width; a plain HStack would push them off the card.
private struct FlowRow: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        var x: CGFloat = 0, y: CGFloat = 0, lineHeight: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x + size.width > width, x > 0 {
                x = 0; y += lineHeight + spacing; lineHeight = 0
            }
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
        return CGSize(width: width == .infinity ? x : width, height: y + lineHeight)
    }

    func placeSubviews(
        in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()
    ) {
        var x = bounds.minX, y = bounds.minY, lineHeight: CGFloat = 0
        for view in subviews {
            let size = view.sizeThatFits(.unspecified)
            if x + size.width > bounds.maxX, x > bounds.minX {
                x = bounds.minX; y += lineHeight + spacing; lineHeight = 0
            }
            view.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
    }
}

private enum MilestonePalette {
    static let entry = Color(red: 0.45, green: 0.58, blue: 1.0)
    static let award = Color(red: 1.0, green: 0.72, blue: 0.32)
    static let correct = Color(red: 0.36, green: 0.85, blue: 0.60)
    static let wrong = Color(red: 0.98, green: 0.52, blue: 0.52)
    static let card = Color(nsColor: .controlBackgroundColor)
    static let inset = Color.primary.opacity(0.04)
    static let code = Color(nsColor: .textBackgroundColor).opacity(0.55)
}

#Preview("entry") {
    ConceptMilestoneView(
        milestone: ConceptMilestone(
            key: "collection-literals", title: "List, dict, set", kind: "entry",
            headline: "New: the three collections",
            why: "Almost every problem reduces to choosing one of these three.",
            sections: [
                ConceptSection(
                    heading: "One line each, three jobs",
                    body: "A list keeps order. A dict maps keys to values. A set keeps unique members.",
                    code: "items = [1, 2, 2]\nages  = {\"ana\": 30}\nseen  = {1, 2}"
                )
            ],
            questions: [
                ConceptQuestion(
                    question: "Membership over 10,000 items — which?",
                    options: ["a list, then in", "a set, then in", "a dict of keys"],
                    answer: 1,
                    why: ["Scans every element.", "Correct — hash-based.", "Works, but stores unread values."]
                )
            ],
            sourceLabel: "Python tutorial — data structures",
            sourceURL: "https://docs.python.org/3/tutorial/datastructures.html"
        ),
        onContinue: {}
    )
    .frame(width: 900, height: 780)
}

#Preview("award") {
    ConceptMilestoneView(
        milestone: ConceptMilestone(
            key: "tuples", title: "Tuples", kind: "mastery",
            headline: "Owned: tuples and unpacking",
            earned: "You can return several values, swap without a temporary, and read pairs straight out of a loop.",
            unlocks: ["dict iteration", "enumerate", "zip"]
        ),
        onContinue: {}
    )
    .frame(width: 900, height: 560)
}

/// The synthesis banner — *"you already own X; this composes them"*.
///
/// Deliberately quieter than `ConceptMilestoneView`: a milestone is a once-ever
/// event worth interrupting for, while a synthesis accompanies an ordinary
/// drill and should inform without stopping the loop. It sits above the prompt
/// rather than over it.
///
/// Shown only when the sidecar found something genuinely earned — it returns
/// nothing when no concept behind this atom is fully mastered, so this view
/// never has to decide whether praise is deserved.
struct SynthesisBanner: View {
    let synthesis: ConceptSynthesis

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                Image(systemName: "square.stack.3d.up")
                    .font(.system(size: 12, weight: .semibold))
                Text(synthesis.pattern.isEmpty
                     ? "BUILDS ON WHAT YOU KNOW"
                     : synthesis.pattern.replacingOccurrences(of: "-", with: " ").uppercased())
                    .font(.system(size: 10, weight: .heavy, design: .rounded))
                    .tracking(1.3)
            }
            .foregroundStyle(SynthesisPalette.tint)

            Text(synthesis.sentence)
                .font(.system(size: 13.5, weight: .medium))
                .foregroundStyle(.primary.opacity(0.92))
                .fixedSize(horizontal: false, vertical: true)

            if !synthesis.building.isEmpty {
                // Progress, never credit: these are concepts the learner is
                // partway through, and the wording must not imply they are owned.
                Text("Still building: \(synthesis.building.joined(separator: " · "))")
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(SynthesisPalette.tint.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(SynthesisPalette.tint.opacity(0.28), lineWidth: 1)
        )
    }
}

private enum SynthesisPalette {
    static let tint = Color(red: 0.55, green: 0.72, blue: 0.45)
}

#Preview("synthesis") {
    SynthesisBanner(synthesis: ConceptSynthesis(
        pattern: "binary-search-on-index",
        owned: ["Loops", "Indexing and slicing"],
        building: ["List, dict, set"],
        sentence: "You already own Loops and Indexing and slicing. This is binary search on index — those parts, composed.",
        structures: ["while-loop", "len"]
    ))
    .padding(30).frame(width: 620)
}
