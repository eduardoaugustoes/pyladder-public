import SwiftUI
import PyLadderLanguages

/// The destinations the left rail can select.
///
/// Subject-first per `docs/nav-architecture.md`: the top level is the SUBJECT
/// you train (Code / Typing / Apply), each with its own lenses. Settings and
/// Projects are separate axes pinned at the bottom — neither is a subject,
/// because neither has a measurement model, which is what that document uses to
/// define a subject.
///
/// Cases without a built screen render an honest `ComingSoon`.
enum Destination: String, CaseIterable {
    // Code — the atom trainer
    case practice = "Practice"
    case progress = "Progress"
    case ladder = "Ladder"
    // Typing — the Proprioceptive Symbol Ladder
    case typingPractice = "Practice "   // trailing space keeps rawValue unique
    case typingLadder = "Ladder "
    case typingProgress = "Progress "
    // Apply — solve real problems, proving knowledge (not just mechanics)
    case applyProblems = "Problems"
    case applySession = "Session"
    case applyResults = "Results"
    // Recall — keep vocabulary precise for a conversation you cannot rehearse
    case recallPractice = "Practice  "  // two trailing spaces; see above
    case recallDecks = "Decks"
    case recallProgress = "Progress  "
    // Exercises — a seeded multi-file project with planted bugs, worked under a
    // clock. A subject, not a peer of Projects: a run is measured (tests passed
    // and time taken), which is what `nav-architecture.md` uses to tell the two
    // apart.
    case exerciseProblems = "Problems "   // trailing space keeps rawValue unique
    case exerciseWorkspace = "Workspace"
    /// Your own code. A workspace, not a subject: nothing here is measured, and
    /// removing it makes the trainer smaller rather than meaningless — the
    /// removal test `nav-architecture.md` uses to tell a peer from a property.
    /// Deliberately has NO lenses; a level with one item does not need an axis.
    case projects = "Projects"
    case settings = "Settings"

    /// Which subject group this belongs to. `nil` = its own axis, pinned apart.
    var subject: String? {
        switch self {
        case .practice, .progress, .ladder: "CODE"
        case .typingPractice, .typingLadder, .typingProgress: "TYPING"
        case .applyProblems, .applySession, .applyResults: "APPLY"
        case .recallPractice, .recallDecks, .recallProgress: "RECALL"
        case .exerciseProblems, .exerciseWorkspace: "EXERCISES"
        case .projects, .settings: nil
        }
    }

    /// The label shown in the rail (rawValue carries a uniqueness hack; this is clean).
    var label: String {
        switch self {
        case .practice, .typingPractice, .recallPractice: "Practice"
        case .progress, .typingProgress, .recallProgress: "Progress"
        case .ladder, .typingLadder: "Ladder"
        case .applyProblems, .exerciseProblems: "Problems"
        case .exerciseWorkspace: "Workspace"
        case .applySession: "Session"
        case .applyResults: "Results"
        case .recallDecks: "Decks"
        case .projects: "Projects"
        case .settings: "Settings"
        }
    }

    var icon: String {
        switch self {
        case .practice, .typingPractice: "keyboard.fill"
        case .recallPractice: "rectangle.on.rectangle.angled"
        case .progress, .typingProgress, .recallProgress: "chart.line.uptrend.xyaxis"
        case .ladder, .typingLadder: "square.grid.2x2.fill"
        case .applyProblems: "list.bullet.rectangle"
        case .exerciseProblems: "shippingbox"
        case .exerciseWorkspace: "hammer.fill"
        case .applySession: "curlybraces"
        case .applyResults: "checkmark.seal"
        case .recallDecks: "rectangle.stack.fill"
        case .projects: "folder.fill"
        case .settings: "gearshape.fill"
        }
    }
}

/// Left navigation rail. Clicking a destination selects it.
struct Sidebar: View {
    @Binding var selection: Destination
    let languages: LanguageSelection

    /// Subject groups → their lens destinations, in ladder order.
    static let groups: [(subject: String, lenses: [Destination])] = [
        ("CODE", [.practice, .ladder, .progress]),
        ("TYPING", [.typingPractice, .typingLadder, .typingProgress]),
        ("APPLY", [.applyProblems, .applySession, .applyResults]),
        ("RECALL", [.recallPractice, .recallDecks, .recallProgress]),
        ("EXERCISES", [.exerciseProblems, .exerciseWorkspace]),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Image(systemName: "chevron.up.chevron.down")
                .font(.system(size: 20, weight: .heavy))
                .foregroundStyle(PyLadderPalette.accent)
                .padding(.bottom, 18)
                .padding(.leading, 4)

            // Absent, not empty, with one language: the rail stays as it was.
            if languages.registry.showsSwitcher {
                LanguageSwitcher(languages: languages)
                    .padding(.bottom, 6)
            }

            ForEach(shownGroups, id: \.subject) { group in
                Text(group.subject)
                    .font(.system(size: 10, weight: .bold, design: .rounded))
                    .tracking(1.2)
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                    .padding(.horizontal, 12)
                    .padding(.top, 12).padding(.bottom, 2)
                ForEach(group.lenses, id: \.self) { railItem($0) }
            }

            Spacer()

            // The non-subject axes, pinned apart from the measured tree.
            railItem(.projects)
            railItem(.settings)
        }
        .padding(.vertical, 24)
        .padding(.horizontal, 12)
        .frame(width: 190, alignment: .leading)
        .background(Color.black.opacity(0.14))
        .overlay(alignment: .trailing) {
            Rectangle().fill(Color.white.opacity(0.06)).frame(width: 1)
        }
    }

    /// The groups the current language offers. RECALL is shared and always
    /// shown; the rest hide rather than grey out (spec §6).
    private var shownGroups: [(subject: String, lenses: [Destination])] {
        Self.groups.filter { languages.current.shows(section: $0.subject) }
    }

    /// Where to land when a switch hides the selected section.
    static func firstShown(for language: LanguageEntry) -> Destination {
        groups.first { language.shows(section: $0.subject) }?.lenses.first ?? .projects
    }

    private func railItem(_ dest: Destination) -> some View {
        let active = selection == dest
        return Button {
            withAnimation(.easeOut(duration: 0.18)) { selection = dest }
        } label: {
            HStack(spacing: 11) {
                Image(systemName: dest.icon)
                    .font(.system(size: 13, weight: .semibold))
                    .frame(width: 18)
                Text(dest.label)
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                Spacer(minLength: 0)
            }
            .foregroundStyle(active ? PyLadderPalette.title : PyLadderPalette.subtle)
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(
                RoundedRectangle(cornerRadius: 9)
                    .fill(active ? PyLadderPalette.accent.opacity(0.16) : .clear)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

/// Picks the language the subject sections teach. Shown only when more than one
/// language is usable.
private struct LanguageSwitcher: View {
    let languages: LanguageSelection

    var body: some View {
        Menu {
            ForEach(languages.registry.languages) { language in
                Button {
                    withAnimation(.easeOut(duration: 0.18)) { languages.select(language.id) }
                } label: {
                    Label(language.title, systemImage: language.icon)
                }
            }
        } label: {
            HStack(spacing: 11) {
                Image(systemName: languages.current.icon)
                    .font(.system(size: 13, weight: .semibold))
                    .frame(width: 18)
                Text(languages.current.title)
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                Spacer(minLength: 0)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 10, weight: .bold))
            }
            .foregroundStyle(PyLadderPalette.title)
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(RoundedRectangle(cornerRadius: 9).fill(PyLadderPalette.card))
            .contentShape(Rectangle())
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
    }
}

/// Honest placeholder for destinations whose screens aren't built yet.
struct ComingSoon: View {
    let destination: Destination

    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: destination.icon)
                .font(.system(size: 44))
                .foregroundStyle(PyLadderPalette.accent.opacity(0.7))
            Text(destination.subject.map { "\($0) · \(destination.label)" } ?? destination.label)
                .font(.system(size: 22, weight: .heavy, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text("Coming soon — this screen isn't built yet.")
                .font(.system(size: 13, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct PyLadderBackground: View {
    var body: some View {
        LinearGradient(
            colors: [PyLadderPalette.bgTop, PyLadderPalette.bgBottom],
            startPoint: .topLeading, endPoint: .bottomTrailing
        )
        .ignoresSafeArea()
    }
}
