import SwiftUI
import AppKit
import PyLadderKit
import PyLadderProject
import PyLadderMarkdown
import PyLadderDocument
import PyLadderAgent
import PyLadderLanguages

/// The Projects workspace: a file tree, a two-pane TDD split, and a run pane.
///
/// The split is the screen's default shape rather than an option, because it
/// automates the loop the workspace exists for — write a failing test on one
/// side, make it pass on the other, run pytest. Which pane a file lands in is
/// decided by what the file *is*, never by which one was clicked, so the test is
/// always in the same place and the loop becomes muscle memory.
///
/// A thin observer over `ProjectSession`, in the same shape as the typing
/// screen over `TypingSession`: it renders state and calls methods, and holds no
/// logic of its own.
struct ProjectsScreen: View {
    @State private var session = ProjectSession()
    private let requests = OpenFileRequests.shared
    @State private var run = RunSession()
    // Projects stay Python, as before profiles: a project's language follows
    // its files, not the selected language (spec §5.5).
    @State private var editors = DocumentEditorCache(profile: LanguageProfiles.python)
    @State private var isShowingRunPane = false
    /// Whether the exercise brief is on screen. On by default, because an
    /// exercise you cannot read the task for is not one you can start; the
    /// toggle exists for when the code needs the width.
    @State private var isShowingInstructions = true
    /// What the run menu offers, rebuilt when the project changes rather than
    /// on every render — it walks the filesystem, and a menu that re-walked the
    /// tree on each redraw would do it on every keystroke.
    @State private var runnableTargets: [RunnableTargets.Target] = []

    /// Ties the Markdown split's two panes together. Off by default: reading one
    /// side while holding the other still is a real thing to want.
    @State private var scrollLock = MarkdownScrollLock()
    @State private var scrollLockEnabled = false
    /// Off until switched on. Built lazily against this screen's session.
    @State private var agent: AgentBridge?

    /// Everything but the two panes hidden — the app sidebar, the header, the
    /// file tree. For actually implementing rather than navigating.
    @Binding var isFocusMode: Bool

    /// The exercise this screen is showing, when it is showing one.
    ///
    /// `nil` in ordinary Projects use, which is the default so every existing
    /// caller is unchanged. Non-nil, the screen opens that workspace instead of
    /// the last project and pins its brief — the only two differences between
    /// the two modes, which is why this is a parameter rather than a fork.
    var exercise: ExerciseWorkspace?

    @State private var isShowingPalette = false
    @State private var paletteQuery = ""
    @State private var paletteSelection = 0
    /// The project's files, walked once. A project's file list changes far
    /// less often than a query does, and re-walking per keystroke would make
    /// typing feel like waiting.
    @State private var indexedFiles: [URL] = []

    private var paletteMatches: [FileFinder.Match] {
        guard let root = session.root else { return [] }
        return FileFinder(root: root, exclusions: session.configuration.effectiveExclusions)
            .match(paletteQuery, in: indexedFiles, limit: 40)
    }

    var body: some View {
        Group {
            if session.root == nil {
                EmptyProjectState(
                    onOpen: openProject,
                    recents: session.recentProjects,
                    onOpenRecent: { session.open($0) }
                )
            } else {
                workspace
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .overlay(alignment: .top) {
            if isShowingPalette {
                FilePalette(
                    matches: paletteMatches,
                    query: $paletteQuery,
                    selection: $paletteSelection,
                    onOpen: openFromPalette,
                    onDismiss: dismissPalette
                )
                .padding(.top, 90)
                .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .overlay(alignment: .bottom) {
            IndentNoticeToast().padding(.bottom, 22)
        }
        .task {
            // Opening happens here rather than in `onAppear` so it runs before
            // the workspace restores its last project: `open` clears the brief,
            // so the two racing would leave the exercise showing without one.
            if let exercise, session.root != exercise.workspace {
                session.openExercise(
                    root: exercise.workspace,
                    instructions: exercise.instructions,
                    entry: exercise.entry
                )
            }
            // The app delegate cannot see into this view's state, so the
            // documents are handed to the quit guard rather than reached for.
            // A guard that cannot see them is one that always says yes.
            // Keyed, so SwiftUI re-running this task replaces the registration
            // rather than stacking another closure that holds the session
            // alive and double-counts its documents.
            UnsavedWorkGuard.shared.addSource(key: "projects") { [session] in
                session.openDocuments
            }
            if agent == nil { agent = AgentBridge(session: session) }
        }
        // Deliberately NOT indexing on `session.root` changing: that fires part
        // way through `open()`, before the configuration is read, so it built
        // the index from a project that was not finished loading. The palette
        // walks the tree when it opens, which is the only point we know the
        // project is complete.
        .onChange(of: session.root) {
            indexedFiles = []
            // A restored session may have asked for focus mode.
            if session.isFocusMode != isFocusMode { isFocusMode = session.isFocusMode }
        }
        .onChange(of: isFocusMode) { session.isFocusMode = isFocusMode }
        .onChange(of: requests.pending.isEmpty, initial: true) {
            for url in requests.drain() { session.openFile(url) }
        }
        // The shortcuts the loop runs on. Hidden buttons rather than
        // `.keyboardShortcut` on the toolbar controls, so they work wherever
        // focus is — including inside the text view.
        .background {
            Button("") { save(session.activeDocument) }
                .keyboardShortcut("s", modifiers: .command)
                .hidden()
            Button("") { runActive() }
                .keyboardShortcut("r", modifiers: .command)
                .hidden()
            Button("") { togglePalette() }
                .keyboardShortcut("p", modifiers: .command)
                .hidden()
            Button("") { withAnimation(.easeOut(duration: 0.18)) { isFocusMode.toggle() } }
                .keyboardShortcut("\\", modifiers: .command)
                .hidden()
            // Arrowing and dismissing only mean something while the palette is
            // up; bound here so they never steal keys from the editor.
            if isShowingPalette {
                Button("") { moveSelection(by: 1) }
                    .keyboardShortcut(.downArrow, modifiers: [])
                    .hidden()
                Button("") { moveSelection(by: -1) }
                    .keyboardShortcut(.upArrow, modifiers: [])
                    .hidden()
                Button("") { dismissPalette() }
                    .keyboardShortcut(.escape, modifiers: [])
                    .hidden()
            }
        }
    }

    // MARK: The palette

    private func togglePalette() {
        guard session.root != nil else { return }
        if isShowingPalette {
            dismissPalette()
        } else {
            // Always re-walk, never "only if empty".
            //
            // The index was built from `.onChange(of: session.root)`, which
            // fires while `open()` is still running — before the project's
            // configuration has loaded and before the tree exists. Whatever
            // that produced then stuck, because an index that is merely wrong
            // is not empty, so the guard never let it be rebuilt. Opening ⌘P
            // showed one file.
            //
            // Walking on open is cheap (four files here, and it is a directory
            // enumeration either way) and it is the only moment we know the
            // project is fully loaded.
            reindexFiles()
            paletteQuery = ""
            paletteSelection = 0
            withAnimation(.easeOut(duration: 0.14)) { isShowingPalette = true }
        }
    }

    private func dismissPalette() {
        withAnimation(.easeOut(duration: 0.12)) { isShowingPalette = false }
    }

    private func openFromPalette(_ url: URL) {
        session.openPair(for: url)
        dismissPalette()
    }

    private func moveSelection(by delta: Int) {
        guard !paletteMatches.isEmpty else { return }
        paletteSelection = min(max(paletteSelection + delta, 0), paletteMatches.count - 1)
    }

    private func reindexFiles() {
        guard let root = session.root else {
            indexedFiles = []
            return
        }
        indexedFiles = FileFinder(
            root: root, exclusions: session.configuration.effectiveExclusions
        ).indexFiles()
    }

    /// Bring every visible editor up to date with its document.
    ///
    /// A no-op when they already agree, which is the case for every edit the
    /// view itself produced.
    private func syncEditors() {
        for document in [session.productionDocument, session.testDocument].compactMap({ $0 }) {
            editors.syncFromDocument(document)
        }
    }

    /// Run whichever pane is focused, as tests when it is the test pane.
    private func runActive() {
        guard let document = session.activeDocument else { return }
        runFile(document, asTests: document === session.testDocument)
    }

    // MARK: The workspace

    private var workspace: some View {
        VStack(spacing: 0) {
            // Focus mode drops the toolbar and the tree, leaving the split at
            // full width. ⌘P is what makes losing the tree survivable.
            if !isFocusMode {
                toolbar
                Divider().overlay(Color.white.opacity(0.06))
            }
            HSplitView {
                if !isFocusMode {
                    FileTreeSidebar(session: session, onOpen: { session.openPair(for: $0) })
                        .frame(minWidth: 180, idealWidth: 240, maxWidth: 380)
                }
                editorSplit
                // Outside `editorSplit`, not a case within it: the split's mode
                // is reassigned from the clicked file on every open, so a brief
                // rendered inside it would disappear as soon as the learner
                // opened a file (`ProjectSession.swift:403`).
                if let instructions = session.instructions, isShowingInstructions {
                    instructionsPane(instructions)
                        .frame(minWidth: 260, idealWidth: 360, maxWidth: 560)
                }
            }
            if isShowingRunPane {
                Divider().overlay(Color.white.opacity(0.06))
                RunOutputPane(run: run, onClose: { isShowingRunPane = false })
                    .frame(minHeight: 140, idealHeight: 200, maxHeight: 340)
            }
        }
        .overlay(alignment: .topTrailing) {
            // Hidden chrome with no visible way back is a trap: the shortcut
            // is only obvious to whoever just pressed it.
            if isFocusMode {
                Button {
                    withAnimation(.easeOut(duration: 0.18)) { isFocusMode = false }
                } label: {
                    Label("Exit Focus  ⌘\\", systemImage: "arrow.down.right.and.arrow.up.left")
                        .font(.system(size: 10, weight: .semibold, design: .rounded))
                        .padding(.horizontal, 9)
                        .padding(.vertical, 5)
                        .background(Capsule().fill(Color.black.opacity(0.35)))
                }
                .buttonStyle(.plain)
                .foregroundStyle(PyLadderPalette.subtle)
                .padding(10)
            }
        }
        // Keyed to `treeRevision`, not to `root`. `root` is assigned part way
        // through `open()`, before the tree has been read — the same trap the
        // palette's index fell into above — whereas `treeRevision` increments
        // after every re-read (`ProjectSession.swift:150-156`). That also makes
        // a file created or deleted outside the editor update the menu, which
        // keying on the project alone would not.
        .onChange(of: session.treeRevision, initial: true) { refreshRunnableTargets() }
        .onChange(of: session.openDocuments.count) {
            // Drop editors for closed files; keeping them would hold every file
            // ever opened alive for the life of the window.
            editors.retainOnly(session.openDocuments)
        }
        // An agent editing over MCP changes the document without anybody
        // typing, so nothing in the view produced the change and nothing in the
        // view knows about it. Without this the screen keeps showing the old
        // text and the next keystroke overwrites the agent's work.
        .onChange(of: session.productionDocument?.revision) { syncEditors() }
        .onChange(of: session.testDocument?.revision) { syncEditors() }
    }

    /// The pair, side by side and always in the same order.
    ///
    /// One layout, two meanings: a module beside its tests, or Markdown beside
    /// its rendered form. In both the thing you edit is on the left and the
    /// thing that tells you whether it is right is on the right.
    @ViewBuilder
    private var editorSplit: some View {
        switch session.splitMode {
        case .code:
            HSplitView {
                pane(
                    title: "Production",
                    document: session.productionDocument,
                    missing: session.missingCounterpart?.role == .production
                        ? session.missingCounterpart : nil
                )
                pane(
                    title: "Tests",
                    document: session.testDocument,
                    missing: session.missingCounterpart?.role == .test
                        ? session.missingCounterpart : nil
                )
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

        case .markdown:
            HSplitView {
                pane(title: "Source", document: session.productionDocument, missing: nil)
                markdownPreview
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

        case .single:
            // No counterpart worth showing, so no split. A config file gets the
            // whole width rather than half of it beside an empty pane
            // apologising for itself.
            pane(
                title: session.productionDocument?.url.pathExtension.uppercased() ?? "File",
                document: session.productionDocument,
                missing: nil
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// The exercise brief, pinned to the right of whatever is being edited.
    ///
    /// Read-only and rendered from a snapshot rather than a live document: the
    /// Markdown split renders the buffer being typed into, because a preview of
    /// a copy would drift from it. Nobody edits the brief, so there is no second
    /// buffer here to drift.
    @ViewBuilder
    private func instructionsPane(_ instructions: ExerciseInstructions) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Text("INSTRUCTIONS")
                    .font(.system(size: 9, weight: .bold, design: .rounded))
                    .tracking(1.1)
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                Spacer()
                Text(instructions.title)
                    .font(.system(size: 9, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.5))
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            Divider().overlay(Color.white.opacity(0.05))

            MarkdownPreview(markdown: instructions.markdown)
                .background(PyLadderPalette.editorFill)
        }
        .frame(maxHeight: .infinity)
    }

    /// The rendered half of a Markdown split.
    ///
    /// Renders the *same* document the left pane edits, not a copy: a preview
    /// of a snapshot would drift from what is being typed.
    @ViewBuilder
    private var markdownPreview: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Text("PREVIEW")
                    .font(.system(size: 9, weight: .bold, design: .rounded))
                    .tracking(1.1)
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                Spacer()
                Button {
                    scrollLockEnabled.toggle()
                    scrollLock.isEnabled = scrollLockEnabled
                } label: {
                    Image(systemName: scrollLockEnabled ? "link" : "link.badge.plus")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(
                            scrollLockEnabled
                                ? PyLadderPalette.accent
                                : PyLadderPalette.subtle.opacity(0.6)
                        )
                }
                .buttonStyle(.plain)
                .help(scrollLockEnabled
                      ? "Scrolling is locked to the source"
                      : "Lock scrolling to the source")
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            Divider().overlay(Color.white.opacity(0.05))

            if let document = session.markdownDocument {
                MarkdownPreview(markdown: document.text) { scroll in
                    // Passed straight through rather than stored first: reading
                    // it back from @State in the same turn would see the old
                    // value, and writing @State during makeNSView is a SwiftUI
                    // violation anyway.
                    connectScrollLock(preview: scroll)
                }
                .onChange(of: document.text) { _, text in
                    scrollLock.documentChanged(markdown: text)
                }
            } else {
                EmptyPaneHint(title: "Preview")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// Wire the lock once both scroll views exist.
    ///
    /// The preview reports its view on creation and the editor's is fetched from
    /// the cache, so which arrives first depends on layout order — hence the
    /// guard rather than an assumption.
    private func connectScrollLock(preview: NSScrollView) {
        guard let document = session.productionDocument else { return }

        let editor = editors.editor(
            for: document,
            onTextChanged: { document.recordHumanEdit(text: $0) }
        ).scroll
        scrollLock.connect(source: editor, preview: preview)
        scrollLock.documentChanged(markdown: document.text)
        scrollLock.isEnabled = scrollLockEnabled
    }

    @ViewBuilder
    private func pane(
        title: String,
        document: TextDocument?,
        missing: ProjectSession.MissingCounterpart?
    ) -> some View {
        VStack(spacing: 0) {
            PaneHeader(
                title: title,
                document: document,
                onSave: { save(document) },
                onRun: { runFile(document, asTests: title == "Tests") }
            )
            Divider().overlay(Color.white.opacity(0.05))

            if let document {
                EditorHost(scrollView: editors.editor(
                    for: document,
                    onTextChanged: { document.recordHumanEdit(text: $0) }
                ).scroll)
                .background(PyLadderPalette.editorFill)
                // Keyed by the document, because `EditorHost.makeNSView`
                // returns a scroll view it was handed and `updateNSView`
                // deliberately does nothing — text flows OUT of the view.
                // Without an identity, opening a second file of the SAME kind
                // keeps this pane's view identity, so SwiftUI calls
                // `updateNSView` rather than `makeNSView` and the previous
                // file's editor stays on screen under the new file's name.
                // A different kind of file happened to work only because it
                // changes `splitMode`, which rebuilt the pane for other reasons.
                .id(ObjectIdentifier(document))
            } else if let missing {
                MissingCounterpartOffer(missing: missing) {
                    session.createMissingCounterpart()
                }
            } else {
                EmptyPaneHint(title: title)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    // MARK: Toolbar

    private var toolbar: some View {
        HStack(spacing: 14) {
            Image(systemName: "folder.fill")
                .foregroundStyle(PyLadderPalette.accent)
            Text(session.configuration.name ?? session.root?.lastPathComponent ?? "")
                .font(.system(size: 14, weight: .bold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)

            if let interpreter = session.selectedInterpreter {
                InterpreterPicker(session: session, selected: interpreter)
            }

            Spacer()

            if !session.problems.isEmpty {
                ProblemsBadge(session: session)
            }

            if !runnableTargets.isEmpty {
                Menu {
                    ForEach(runnableTargets) { target in
                        Button(target.menuTitle) { runTarget(target) }
                    }
                } label: {
                    Label("Run", systemImage: "play.fill")
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                }
                .menuStyle(.borderlessButton)
                .fixedSize()
                .foregroundStyle(PyLadderPalette.accent)
                .help("Run any file in this project")
            }

            if session.instructions != nil {
                Button { isShowingInstructions.toggle() } label: {
                    Label("Instructions", systemImage: "doc.text")
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                }
                .buttonStyle(.plain)
                .foregroundStyle(isShowingInstructions
                    ? PyLadderPalette.accent : PyLadderPalette.subtle)
            }

            Button { togglePalette() } label: {
                Label("Go to File", systemImage: "magnifyingglass")
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
            }
            .buttonStyle(.plain)
            .foregroundStyle(PyLadderPalette.subtle)
            .help("Go to file (⌘P)")

            if let agent { AgentToggle(bridge: agent) }

            Button {
                withAnimation(.easeOut(duration: 0.18)) { isFocusMode = true }
            } label: {
                Label("Focus", systemImage: "arrow.up.left.and.arrow.down.right")
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
            }
            .buttonStyle(.plain)
            .foregroundStyle(PyLadderPalette.subtle)
            .help("Hide everything but the code (⌘\\)")

            Button {
                isShowingRunPane.toggle()
            } label: {
                Label("Output", systemImage: "terminal")
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
            }
            .buttonStyle(.plain)
            .foregroundStyle(isShowingRunPane
                ? PyLadderPalette.accent : PyLadderPalette.subtle)

            Button("Open…") { openProject() }
                .font(.system(size: 12, weight: .semibold, design: .rounded))
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
    }

    // MARK: Actions

    private func openProject() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Open Project"
        guard panel.runModal() == .OK, let url = panel.url else { return }

        session.open(url)
        // macOS keeps the recents list for us — File ▸ Open Recent works with
        // no menu of our own to build or persist.
        NSDocumentController.shared.noteNewRecentDocumentURL(url)
    }

    /// Save, and say so when it did not happen.
    ///
    /// A conflict is *returned*, not thrown, so a bare `_ = try save()`
    /// swallowed it: ⌘S on a file changed underneath you wrote nothing,
    /// reported nothing, and left the unsaved dot showing with no explanation.
    @discardableResult
    private func save(_ document: TextDocument?) -> Bool {
        guard let document else { return false }
        do {
            if try document.save() == .conflict {
                session.reportProblem(
                    summary: "\(document.url.lastPathComponent) changed on disk",
                    detail: "Not saved — your version was kept. Reload it or save over it."
                )
                return false
            }
            // Saving is the human deciding they have seen it. Leaving the flag
            // set would warn about an agent edit that was already reviewed and
            // committed to disk, and a warning that fires when nothing is wrong
            // stops being read.
            document.acknowledgeAgentEdits()
            return true
        } catch {
            session.reportProblem(
                summary: "Couldn't save \(document.url.lastPathComponent)",
                detail: "\(error)"
            )
            return false
        }
    }

    /// Rebuild the run menu. Cheap, but not free: it walks the project, so it
    /// happens when the root changes rather than on every redraw.
    private func refreshRunnableTargets() {
        guard let root = session.root else {
            runnableTargets = []
            return
        }
        runnableTargets = RunnableTargets().targets(under: root, entry: session.entryFile)
    }

    /// Run a file chosen from the menu rather than the one being edited.
    ///
    /// Opened first, because `runFile` saves before running and a file with no
    /// document has no buffer to save — and because running something the
    /// learner cannot see is how you get output nobody can explain.
    private func runTarget(_ target: RunnableTargets.Target) {
        guard let document = session.openDocument(at: target.url) else { return }
        runFile(document, asTests: target.isTests)
    }

    /// Run implies save, so what executes is what is on screen.
    private func runFile(_ document: TextDocument?, asTests: Bool) {
        guard let document,
              let interpreter = session.selectedInterpreter,
              let root = session.root else { return }

        // Run implies save, so what executes is what is on screen. If the save
        // did not happen the run must not either — otherwise pytest reports on
        // the stale file on disk while the user reads the results as though
        // they described the buffer in front of them.
        guard save(document) else { return }

        isShowingRunPane = true
        if asTests {
            run.runTests(
                target: document.url, interpreter: interpreter.url, workingDirectory: root
            )
        } else {
            run.run(
                file: document.url, interpreter: interpreter.url, workingDirectory: root
            )
        }
    }
}

// MARK: - Pane chrome

private struct PaneHeader: View {
    let title: String
    let document: TextDocument?
    let onSave: () -> Void
    let onRun: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Text(title.uppercased())
                .font(.system(size: 9, weight: .bold, design: .rounded))
                .tracking(1.1)
                .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))

            if let document {
                Text(document.url.lastPathComponent)
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                    .foregroundStyle(PyLadderPalette.title)
                if document.isDirty {
                    // The universal unsaved dot, so the state is legible without
                    // reading any words.
                    Circle()
                        .fill(PyLadderPalette.streak)
                        .frame(width: 6, height: 6)
                }
            }

            Spacer()

            if document != nil {
                Button(action: onSave) { Image(systemName: "arrow.down.doc") }
                    .buttonStyle(.plain)
                    .help("Save (⌘S)")
                Button(action: onRun) { Image(systemName: "play.fill") }
                    .buttonStyle(.plain)
                    .help("Save and run (⌘R)")
            }
        }
        .font(.system(size: 11))
        .foregroundStyle(PyLadderPalette.subtle)
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
    }
}

/// Shown when one half of the pair has no file yet.
private struct MissingCounterpartOffer: View {
    let missing: ProjectSession.MissingCounterpart
    let onCreate: () -> Void

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: "questionmark.folder")
                .font(.system(size: 32))
                .foregroundStyle(PyLadderPalette.subtle.opacity(0.6))
            Text(missing.role == .test ? "No tests for this file" : "No source for this test")
                .font(.system(size: 14, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            // The exact path, so creating it is a decision rather than a leap.
            Text(missing.url.lastPathComponent)
                .font(.system(size: 11, design: .monospaced))
                .foregroundStyle(PyLadderPalette.subtle)
            Button("Create it", action: onCreate)
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(PyLadderPalette.editorFill.opacity(0.4))
    }
}

private struct EmptyPaneHint: View {
    let title: String

    var body: some View {
        Text("Open a file to see its \(title == "Tests" ? "tests" : "source") here")
            .font(.system(size: 12, weight: .medium, design: .rounded))
            .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(PyLadderPalette.editorFill.opacity(0.3))
    }
}

// MARK: - Empty state

private struct EmptyProjectState: View {
    let onOpen: () -> Void
    let recents: [URL]
    let onOpenRecent: (URL) -> Void

    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "folder.badge.plus")
                .font(.system(size: 46))
                .foregroundStyle(PyLadderPalette.accent.opacity(0.75))
            Text("Open a Python project")
                .font(.system(size: 22, weight: .heavy, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text("Its tests open beside it, so the loop stays in one window.")
                .font(.system(size: 13, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
            Button("Choose Folder…", action: onOpen)
                .buttonStyle(.borderedProminent)

            // Reopening what you were just working on should not mean walking
            // the filesystem again.
            if !recents.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("RECENT")
                        .font(.system(size: 9, weight: .bold, design: .rounded))
                        .tracking(1.1)
                        .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                        .padding(.bottom, 2)

                    ForEach(recents, id: \.self) { url in
                        Button { onOpenRecent(url) } label: {
                            HStack(spacing: 7) {
                                Image(systemName: "folder")
                                    .font(.system(size: 10))
                                    .foregroundStyle(PyLadderPalette.accent.opacity(0.8))
                                Text(url.lastPathComponent)
                                    .font(.system(size: 12, weight: .semibold,
                                                  design: .rounded))
                                    .foregroundStyle(PyLadderPalette.title.opacity(0.9))
                                // The parent directory disambiguates the two
                                // projects everyone has called "api".
                                Text(url.deletingLastPathComponent().lastPathComponent)
                                    .font(.system(size: 10, design: .rounded))
                                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                                Spacer(minLength: 0)
                            }
                            .padding(.vertical, 4)
                            .padding(.horizontal, 8)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .frame(width: 320, alignment: .leading)
                .padding(.top, 12)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// The rendered half of a Markdown split.
private struct MarkdownPreview: NSViewRepresentable {
    let markdown: String
    /// Handed the scroll view once it exists, so the split can tie the two panes
    /// together. The preview does not know what is done with it.
    var onScrollView: ((NSScrollView) -> Void)?

    func makeNSView(context: Context) -> NSScrollView {
        let textView = NSTextView()
        textView.isEditable = false
        textView.drawsBackground = false
        textView.textContainerInset = NSSize(width: 16, height: 14)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        // Same container setup the editor needs: without it the view keeps its
        // initial height and a long document is cut off at the viewport with
        // nothing to scroll.
        textView.autoresizingMask = [.width]
        textView.maxSize = NSSize(
            width: CGFloat.greatestFiniteMagnitude,
            height: CGFloat.greatestFiniteMagnitude
        )
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.size = NSSize(
            width: 0, height: CGFloat.greatestFiniteMagnitude
        )
        // Selectable, because the point of a preview is often to copy from it.
        textView.isSelectable = true

        let scroll = NSScrollView()
        scroll.documentView = textView
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.autohidesScrollers = true
        scroll.contentView.autoresizesSubviews = true
        onScrollView?(scroll)
        return scroll
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        guard let textView = scrollView.documentView as? NSTextView else { return }
        // Re-rendering on every keystroke is affordable because the parser
        // works on a string and these are documents, not source trees. If it
        // ever isn't, debounce here rather than showing stale output.
        textView.textStorage?.setAttributedString(
            MarkdownRenderer().render(markdown)
        )
    }
}

// MARK: - Problems

private struct ProblemsBadge: View {
    let session: ProjectSession

    var body: some View {
        Menu {
            ForEach(session.problems) { problem in
                Button("\(problem.summary) — \(problem.detail)") {
                    session.dismissProblem(problem)
                }
            }
        } label: {
            Label("\(session.problems.count)", systemImage: "exclamationmark.triangle.fill")
                .font(.system(size: 11, weight: .bold, design: .rounded))
                .foregroundStyle(PyLadderPalette.fail)
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
    }
}

// MARK: - Interpreter

private struct InterpreterPicker: View {
    let session: ProjectSession
    let selected: DiscoveredInterpreter

    var body: some View {
        Menu {
            ForEach(session.interpreterCandidates) { candidate in
                Button {
                    try? session.selectInterpreter(candidate)
                } label: {
                    // Every option says where it came from: a silent
                    // interpreter choice is what makes a wrong one cost an hour.
                    Text("\(candidate.origin) — \(candidate.url.path)")
                }
            }
        } label: {
            Label(selected.origin, systemImage: "chevron.down")
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
    }
}
