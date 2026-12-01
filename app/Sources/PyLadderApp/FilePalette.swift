import SwiftUI
import PyLadderProject

/// ⌘P — switch files without leaving the keyboard.
///
/// This is what makes the file tree optional rather than merely collapsible.
/// Reaching for the mouse breaks the write-a-test / make-it-pass loop, so focus
/// mode can hide the tree entirely only because there is a faster way to reach
/// a file than pointing at one.
struct FilePalette: View {
    let matches: [FileFinder.Match]
    @Binding var query: String
    @Binding var selection: Int
    let onOpen: (URL) -> Void
    let onDismiss: () -> Void

    @FocusState private var queryFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            queryField
            if !matches.isEmpty {
                Divider().overlay(Color.white.opacity(0.08))
                results
            }
        }
        .frame(width: 560)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color.white.opacity(0.10), lineWidth: 1)
        )
        .shadow(color: .black.opacity(0.4), radius: 30, y: 12)
        .onAppear { queryFocused = true }
    }

    private var queryField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass")
                .foregroundStyle(PyLadderPalette.subtle)
            TextField("Go to file…", text: $query)
                .textFieldStyle(.plain)
                .font(.system(size: 15, design: .rounded))
                .focused($queryFocused)
                .onSubmit(openSelection)
                // Typing resets the highlight to the best match, which is what
                // the top of a re-ranked list means.
                .onChange(of: query) { selection = 0 }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }

    private var results: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(Array(matches.enumerated()), id: \.element.id) { index, match in
                        row(match, isSelected: index == selection)
                            .id(index)
                            .onTapGesture { onOpen(match.url) }
                    }
                }
            }
            .frame(maxHeight: 320)
            .onChange(of: selection) {
                // Keep the highlight on screen when arrowing past the fold.
                proxy.scrollTo(selection, anchor: .center)
            }
        }
    }

    private func row(_ match: FileFinder.Match, isSelected: Bool) -> some View {
        HStack(spacing: 9) {
            Image(systemName: icon(for: match))
                .font(.system(size: 11))
                .foregroundStyle(PyLadderPalette.accent.opacity(0.85))
                .frame(width: 14)

            Text(match.name)
                .font(.system(size: 13, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)

            // Two files can share a name — `__init__.py` most of all — so the
            // path is what tells them apart.
            Text(match.relativePath)
                .font(.system(size: 11, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle.opacity(0.75))
                .lineLimit(1)
                .truncationMode(.head)

            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 7)
        .background(isSelected ? PyLadderPalette.accent.opacity(0.20) : .clear)
        .contentShape(Rectangle())
    }

    private func icon(for match: FileFinder.Match) -> String {
        if match.name.hasSuffix(".md") { return "doc.richtext" }
        let stem = (match.name as NSString).deletingPathExtension
        if stem.hasPrefix("test_") || stem.hasSuffix("_test") { return "checkmark.circle" }
        return "doc.text.fill"
    }

    private func openSelection() {
        guard matches.indices.contains(selection) else { return }
        onOpen(matches[selection].url)
    }
}
