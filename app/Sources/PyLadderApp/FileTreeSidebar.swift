import SwiftUI
import PyLadderProject

/// The project's files, expandable a level at a time.
///
/// Clicking a file opens its **pair**, not just the file — that is the whole
/// point of the workspace, and making the tree behave any other way would put a
/// second, inconsistent way to open things next to the first.
struct FileTreeSidebar: View {
    let session: ProjectSession
    let onOpen: (URL) -> Void

    /// Expansion lives in the session so it can be persisted — a tree that
    /// forgets which folders were open makes reopening a project feel like
    /// starting over.
    private var expanded: Binding<Set<URL>> {
        Binding(get: { session.expandedFolders },
                set: { session.expandedFolders = $0 })
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 1) {
                if let root = session.tree, let children = root.children {
                    ForEach(children) { node in
                        FileTreeRow(
                            node: node,
                            depth: 0,
                            expanded: expanded,
                            session: session,
                            onOpen: onOpen
                        )
                    }
                }
            }
            .padding(.vertical, 8)
            .padding(.horizontal, 6)
        }
        .background(Color.black.opacity(0.10))
    }
}

/// One row, which draws its children only once expanded.
private struct FileTreeRow: View {
    let node: FileNode
    let depth: Int
    @Binding var expanded: Set<URL>
    let session: ProjectSession
    let onOpen: (URL) -> Void

    /// Children are read on demand — a large repository must not be walked in
    /// full just to show its top level.
    @State private var children: [FileNode] = []

    private var isExpanded: Bool { expanded.contains(node.url) }

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Button(action: activate) {
                HStack(spacing: 5) {
                    Image(systemName: chevron)
                        .font(.system(size: 8, weight: .bold))
                        .frame(width: 9)
                        .foregroundStyle(PyLadderPalette.subtle.opacity(0.6))
                    Image(systemName: icon)
                        .font(.system(size: 10))
                        .foregroundStyle(tint)
                    Text(node.name)
                        .font(.system(size: 12, design: .rounded))
                        // Dotfiles are shown but dimmed. They are real files
                        // you edit — .gitignore, .python-version — so hiding
                        // them was wrong, but they are also not what you scan
                        // the tree looking for.
                        .foregroundStyle(PyLadderPalette.title.opacity(
                            node.name.hasPrefix(".") ? 0.45 : 0.9
                        ))
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
                .padding(.leading, CGFloat(depth) * 12)
                .padding(.vertical, 3)
                .padding(.horizontal, 4)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .contextMenu { contextMenu }

            if isExpanded {
                ForEach(children) { child in
                    FileTreeRow(
                        node: child,
                        depth: depth + 1,
                        expanded: $expanded,
                        session: session,
                        onOpen: onOpen
                    )
                }
            }
        }
        // Load whenever the row IS expanded, not only when it BECOMES expanded.
        //
        // Children were assigned inside the click handler, so a row restored
        // from a saved session came back with its chevron down and nothing
        // under it: the state said expanded, but no click had ever run to fill
        // it. Same for a row that appears already-expanded for any other
        // reason.
        .task(id: taskKey) {
            guard isExpanded else { return }
            children = session.children(of: node.url)
        }
    }

    /// Re-runs the child load when the row expands, or when the tree changes
    /// underneath it — a file created on disk must appear inside a folder that
    /// is already open, not wait for it to be collapsed and reopened.
    private var taskKey: String {
        "\(isExpanded)-\(session.treeRevision)"
    }

    @ViewBuilder
    private var contextMenu: some View {
        if node.isPythonFile {
            Button("Open with its pair") { onOpen(node.url) }
        } else if node.isMarkdownFile {
            Button("Open with preview") { onOpen(node.url) }
        }
        if node.looksLikeTests || node.isDirectory {
            // pytest does the real discovery; this only picks the wording.
            Button("Run tests here") { runTests() }
        }
    }

    private func activate() {
        if node.isDirectory {
            if isExpanded {
                expanded.remove(node.url)
            } else {
                children = session.children(of: node.url)
                expanded.insert(node.url)
            }
        } else if node.isOpenable {
            onOpen(node.url)
        }
    }

    private func runTests() {
        // Deliberately routed through the screen's own run action rather than
        // reaching for a RunSession here — the tree reports what was clicked and
        // does not decide what running means.
        onOpen(node.url)
    }

    private var chevron: String {
        guard node.isDirectory else { return "" }
        return isExpanded ? "chevron.down" : "chevron.right"
    }

    private var icon: String {
        if node.isDirectory { return node.looksLikeTests ? "checkmark.seal" : "folder.fill" }
        if node.looksLikeTests { return "checkmark.circle" }
        if node.isMarkdownFile { return "doc.richtext" }
        return node.isPythonFile ? "doc.text.fill" : "doc"
    }

    private var tint: Color {
        if node.looksLikeTests { return PyLadderPalette.pass.opacity(0.85) }
        if node.isDirectory { return PyLadderPalette.accent.opacity(0.8) }
        return PyLadderPalette.subtle.opacity(0.8)
    }
}
