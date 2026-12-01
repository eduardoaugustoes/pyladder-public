import Foundation
import Observation
import PyLadderDocument

/// The headless brain of the Projects workspace: which project is open, which
/// files are in tabs, which one is showing, and which interpreter will run them.
///
/// Mirrors `TypingSession`'s shape deliberately — `@MainActor @Observable`,
/// holding the state a view renders and none of the view itself. The workspace
/// screen is a thin observer: it reads `openDocuments` and `activeDocument` and
/// calls these methods, exactly as the typing screen does with its session.
///
/// Tabs live here rather than in a `DocumentStore` type. An ordered list plus a
/// selected index is what view state *is*; wrapping it in a module would be a
/// shallow module — an array with opinions — and would put the definition of
/// "which file is showing" one indirection away from the screen that shows it.
@MainActor
@Observable
public final class ProjectSession {

    // MARK: What is open

    /// The open project, or `nil` on the empty state.
    public private(set) var root: URL?
    public private(set) var configuration = ProjectConfiguration()
    public private(set) var tree: FileNode?

    /// Open tabs, left to right.
    public private(set) var openDocuments: [TextDocument] = []
    /// Index into `openDocuments`. Kept as an index rather than a document
    /// reference so "which tab" survives a document being replaced.
    public private(set) var activeIndex: Int?

    // MARK: The TDD pair

    /// The two panes: production on one side, its tests on the other.
    ///
    /// This is the workspace's default shape rather than an optional mode,
    /// because it automates the loop the editor exists to support — write a
    /// failing test, make it pass, run pytest — and having to go and find the
    /// counterpart by hand is the friction it removes.
    public private(set) var productionDocument: TextDocument?
    public private(set) var testDocument: TextDocument?

    /// What the two panes currently mean.
    ///
    /// The split has one shape and two uses: a module beside its tests, or a
    /// Markdown source beside its rendered form. Both put the thing you edit on
    /// the left and the thing that tells you whether it is right on the right,
    /// so one layout serves both.
    public private(set) var splitMode: SplitMode = .code

    /// The exercise brief pinned beside the editor, when one is open.
    ///
    /// Deliberately **not** a `SplitMode` case: the mode is reassigned from the
    /// clicked file's extension on every open (`openPair`, below), so a brief
    /// held there would vanish the moment the learner opened a Python file.
    /// `nil` in ordinary Projects use, where there is no brief to show.
    public internal(set) var instructions: ExerciseInstructions?

    /// The exercise's starting file, when one is open.
    ///
    /// Kept so the run menu can put it first and *keep* it first. Deriving that
    /// from `activeDocument` instead would reorder the menu every time the
    /// learner clicked a file, which makes a menu you have to read before every
    /// use.
    public internal(set) var entryFile: URL?

    /// The Markdown file being previewed, when `splitMode` is `.markdown`.
    /// The right pane renders this same document rather than a second buffer —
    /// a preview of a copy would drift from what is being typed.
    public var markdownDocument: TextDocument? {
        splitMode == .markdown ? productionDocument : nil
    }

    /// Projects opened before, newest first.
    public var recentProjects: [URL] { recents.urls }
    private let recents = RecentProjects()

    /// Where a missing counterpart would be created, and what it would be.
    ///
    /// Non-nil when one side of the pair has no file yet: the split still opens,
    /// showing an offer rather than an empty pane, so the answer to "there are
    /// no tests for this" is one click instead of a detour through the
    /// filesystem.
    public private(set) var missingCounterpart: MissingCounterpart?

    public struct MissingCounterpart: Equatable, Sendable {
        public let url: URL
        /// What the file would be — a test for the open production file, or the
        /// module a test is written against.
        public let role: TestPairing.Role
        /// The pair it completes, kept so creating it needs no re-derivation.
        let pair: TestPairing.Pair
    }

    public var activeDocument: TextDocument? {
        guard let activeIndex, openDocuments.indices.contains(activeIndex) else {
            return nil
        }
        return openDocuments[activeIndex]
    }

    /// Any unsaved work anywhere. The app must not terminate while true (N6).
    public var hasUnsavedChanges: Bool {
        openDocuments.contains { $0.isDirty }
    }

    // MARK: Interpreter

    /// Every interpreter that could run this project, best first. Always
    /// visible: a proposal the user can inspect and override, never a silent
    /// choice (N15).
    public private(set) var interpreterCandidates: [DiscoveredInterpreter] = []
    /// The one that will actually be used.
    public private(set) var selectedInterpreter: DiscoveredInterpreter?

    // MARK: Problems worth showing

    /// Something the user needs to know about — a file that would not open, a
    /// save that failed. Surfaced rather than logged, because a silent failure
    /// during autosave means typing for ten minutes with nothing reaching disk.
    public private(set) var problems: [Problem] = []

    public struct Problem: Identifiable, Equatable, Sendable {
        public let id = UUID()
        public let summary: String
        public let detail: String
    }

    private let treeReader: FileTreeReader
    private let discovery = InterpreterDiscovery()

    /// Watches the project for changes made outside the editor.
    ///
    /// Without this the file tree is a snapshot from whenever the project was
    /// opened — a `git checkout`, another editor, or our own
    /// `createMissingCounterpart` in an already-expanded folder all leave it
    /// showing files that are gone and hiding files that exist. It is also what
    /// makes the conflict handling reachable at all: a document only learns its
    /// file changed underneath it if something tells it to look.
    private var watcher: DirectoryWatcher?

    /// Files whose on-disk state stopped matching what we last knew.
    ///
    /// Surfaced rather than resolved: a dirty buffer whose file changed is a
    /// decision only the human can make (N4).
    public private(set) var externallyChanged: Set<URL> = []

    /// Increments whenever the tree is re-read.
    ///
    /// An expanded row holds its own children, so replacing `tree` alone does
    /// not reach it — the row has to be told to look again. A counter is the
    /// signal it can watch; comparing whole trees would be more work for the
    /// same answer.
    public private(set) var treeRevision: Int = 0

    public init(treeReader: FileTreeReader = FileTreeReader()) {
        self.treeReader = treeReader
    }

    // MARK: Opening a project

    /// Open a folder as the current project.
    ///
    /// A folder with no configuration opens exactly like one that has it —
    /// nothing is written, nothing is required.
    public func open(_ url: URL) {
        let root = url.resolvingSymlinksInPath()
        self.root = root
        problems.removeAll()

        let paths = ProjectPaths(root: root)
        do {
            configuration = try ProjectConfiguration.load(from: paths)
        } catch {
            // A hand-edited config that no longer parses must not be silently
            // replaced by defaults — the next save would overwrite their work.
            configuration = ProjectConfiguration()
            problems.append(Problem(
                summary: "Couldn't read .pyladder/project.json",
                detail: "Using defaults. The file was left untouched."
            ))
        }

        refreshTree()
        refreshInterpreters()

        // Opening a different project closes the previous one's tabs; they
        // belong to that project, not to the window.
        openDocuments.removeAll()
        activeIndex = nil
        clearPair()
        // The brief belongs to the exercise, not the window. Left behind, it
        // would sit beside an unrelated project describing tasks for files that
        // are no longer open.
        instructions = nil
        entryFile = nil

        recents.record(root)
        startWatching(root)
        restoreWorkspace(at: root)
    }

    /// Open a prepared exercise workspace: the folder, its brief, its entry file.
    ///
    /// One call rather than three, because the three are not independent — a
    /// brief loaded before `open` would be cleared by it, and an entry opened
    /// before `open` would belong to the previous project. Ordering this here
    /// means no caller can get it wrong.
    ///
    /// The folder is an ordinary project as far as everything below is
    /// concerned: the tree, the pairing, the interpreter discovery and the
    /// runner all work on it unchanged. That is the whole reason exercises are
    /// seeded as real directories rather than as a bespoke document format.
    public func openExercise(root: URL, instructions instructionsURL: URL, entry: URL) {
        open(root)
        // After `open`, which clears both.
        instructions = ExerciseInstructions.load(from: instructionsURL)
        entryFile = entry
        openPair(for: entry)
    }

    // MARK: Remembering where you were

    /// Folders the user had expanded. Owned here rather than in the view so it
    /// can be persisted; the tree reads it and reports changes back.
    public var expandedFolders: Set<URL> = [] {
        didSet { saveWorkspace() }
    }

    /// Whether the chrome was hidden. Same reason.
    public var isFocusMode: Bool = false {
        didSet { saveWorkspace() }
    }

    /// Reopen what was open last time.
    ///
    /// Files that have since vanished are skipped rather than reported: a file
    /// deleted between sessions is not an error to explain, it is simply not
    /// there any more.
    private func restoreWorkspace(at root: URL) {
        let state = WorkspaceState.load(from: ProjectPaths(root: root))
        guard !state.isEmpty else { return }

        isRestoring = true
        defer { isRestoring = false }

        expandedFolders = Set(
            state.expandedFolders.map { root.appendingPathComponent($0) }
                .filter { FileManager.default.fileExists(atPath: $0.path) }
        )
        isFocusMode = state.isFocusMode

        // Opening the active file last leaves it focused and its pair loaded,
        // which is the state the user actually left.
        let active = state.resolvedActiveFile(root: root)
        for url in state.resolvedOpenFiles(root: root) where url != active {
            openDocument(at: url)
        }
        if let active { openPair(for: active) }
    }

    /// Guards against writing state back while it is being restored, which
    /// would persist a half-built session over the real one.
    private var isRestoring = false

    private func saveWorkspace() {
        guard !isRestoring, let root else { return }
        WorkspaceState(
            openFiles: WorkspaceState.relativePaths(openDocuments.map(\.url), root: root),
            activeFile: activeDocument.map {
                WorkspaceState.relativePaths([$0.url], root: root).first
            } ?? nil,
            expandedFolders: WorkspaceState.relativePaths(
                Array(expandedFolders), root: root
            ),
            isFocusMode: isFocusMode
        ).save(to: ProjectPaths(root: root))
    }

    // MARK: Watching the project

    private func startWatching(_ root: URL) {
        watcher?.stop()
        // Callbacks arrive on the watcher's own queue, so everything they touch
        // is hopped back to the main actor — the tree and the documents are
        // main-actor state and reading them from a background queue is exactly
        // the race Swift 6 exists to refuse.
        let watcher = DirectoryWatcher(
            root: root,
            onChange: { [weak self] changes in
                Task { @MainActor in self?.absorb(changes) }
            },
            onRescanRequired: { [weak self] _ in
                Task { @MainActor in self?.refreshTree() }
            }
        )
        watcher.start()
        self.watcher = watcher
    }

    /// React to what changed on disk.
    private func absorb(_ changes: [DirectoryWatcher.Change]) {
        // Our own saves are not news. FSEvents tells us which events this
        // process caused, which is what stops a save presenting itself as an
        // external change and asking the user to resolve a conflict with
        // themselves.
        let external = changes.filter { !$0.isOurOwnWrite }
        guard !external.isEmpty else { return }

        // Anything created, removed or renamed changes the shape of the tree.
        if external.contains(where: { $0.created || $0.removed || $0.renamed }) {
            refreshTree()
        }

        // A document whose file moved underneath it needs to know. Clean
        // buffers reload silently; dirty ones become a decision for the human.
        for document in openDocuments {
            let path = document.url.resolvingSymlinksInPath()
            guard external.contains(where: { $0.url.resolvingSymlinksInPath() == path })
            else { continue }
            reconcile(document)
        }
    }

    private func reconcile(_ document: TextDocument) {
        guard let state = try? document.compareWithDisk() else { return }
        switch state {
        case .unchanged:
            externallyChanged.remove(document.url)
        case .changedWhileClean:
            // Nothing to lose, so take what is on disk. Refusing to reload a
            // clean buffer would leave the editor showing text that no longer
            // exists anywhere.
            try? document.reloadFromDisk()
            externallyChanged.remove(document.url)
        case .conflict:
            externallyChanged.insert(document.url)
            reportProblem(
                summary: "\(document.url.lastPathComponent) changed on disk",
                detail: "You have unsaved changes. Saving will not overwrite it "
                    + "until you decide."
            )
        case .deleted:
            externallyChanged.insert(document.url)
            reportProblem(
                summary: "\(document.url.lastPathComponent) was deleted",
                detail: "Your version is still open. Saving will recreate the file."
            )
        }
    }

    public func close() {
        root = nil
        tree = nil
        configuration = ProjectConfiguration()
        openDocuments.removeAll()
        activeIndex = nil
        interpreterCandidates = []
        selectedInterpreter = nil
        problems.removeAll()
        clearPair()
        watcher?.stop()
        watcher = nil
        externallyChanged.removeAll()
    }

    private func clearPair() {
        productionDocument = nil
        testDocument = nil
        missingCounterpart = nil
    }

    /// Re-read a directory's children, for an expanded folder or after the
    /// watcher reports the tree changed.
    public func children(of directory: URL) -> [FileNode] {
        FileTreeReader(exclusions: configuration.effectiveExclusions)
            .children(of: directory)
    }

    // MARK: Tabs

    /// Open a file in a tab, or focus it if already open.
    ///
    /// Opening the same file twice would give two buffers over one file, each
    /// able to overwrite the other — so the same path always resolves to the
    /// same tab.
    @discardableResult
    public func openDocument(at url: URL) -> TextDocument? {
        let target = url.resolvingSymlinksInPath()

        if let existing = openDocuments.firstIndex(where: {
            $0.url.resolvingSymlinksInPath() == target
        }) {
            activeIndex = existing
            saveWorkspace()
            return openDocuments[existing]
        }

        do {
            let document = try TextDocument(contentsOf: url)
            openDocuments.append(document)
            activeIndex = openDocuments.count - 1
            saveWorkspace()
            return document
        } catch {
            // Refusing to open is the correct outcome for a file we cannot
            // decode; guessing an encoding would corrupt it on the next save.
            problems.append(Problem(
                summary: "Couldn't open \(url.lastPathComponent)",
                detail: "\(error)"
            ))
            return nil
        }
    }

    public func selectDocument(at index: Int) {
        guard openDocuments.indices.contains(index) else { return }
        activeIndex = index
        saveWorkspace()
    }

    // MARK: The TDD pair

    /// Open a file and its counterpart together, filling both panes.
    ///
    /// Either side may be handed in — picking a test opens its subject, picking
    /// a module opens its tests — and the pane each lands in is decided by what
    /// the file *is*, not by which one was clicked. That consistency is the
    /// point: the test is always on the same side, so the loop becomes muscle
    /// memory rather than a lookup.
    ///
    /// When no counterpart exists the split still opens, with
    /// ``missingCounterpart`` describing what to create.
    @discardableResult
    public func openPair(for url: URL) -> TestPairing.Pair? {
        guard let root else { return nil }

        // Markdown pairs with its own rendered form, and everything that is
        // neither Python nor Markdown has no counterpart worth looking for. In
        // both cases there is nothing on disk to find.
        splitMode = SplitMode.mode(for: url)
        if splitMode != .code {
            let document = openDocument(at: url)
            productionDocument = document
            testDocument = nil
            missingCounterpart = nil
            return nil
        }

        let pairing = TestPairing(projectRoot: root)
        let pair = pairing.pair(for: url)

        let opened = openDocument(at: pair.file)
        assign(opened, role: pair.role)

        if let counterpart = pair.counterpart {
            let other = openDocument(at: counterpart)
            assign(other, role: pair.role == .production ? .test : .production)
            missingCounterpart = nil
            // Selection returns to the file actually asked for; opening the
            // counterpart is help, not a change of subject.
            if let index = openDocuments.firstIndex(where: { $0 === opened }) {
                activeIndex = index
            }
        } else {
            assign(nil, role: pair.role == .production ? .test : .production)
            missingCounterpart = MissingCounterpart(
                url: pair.proposedCounterpart,
                role: pair.role == .production ? .test : .production,
                pair: pair
            )
        }
        return pair
    }

    private func assign(_ document: TextDocument?, role: TestPairing.Role) {
        switch role {
        case .production: productionDocument = document
        case .test: testDocument = document
        }
    }

    /// Create the missing counterpart and open it beside its pair.
    ///
    /// A created test arrives with a failing test in it rather than empty: the
    /// first step of the loop is already taken, and a red test is a more useful
    /// starting point than a blank page.
    @discardableResult
    public func createMissingCounterpart() -> TextDocument? {
        guard let missing = missingCounterpart, let root else { return nil }

        do {
            let pairing = TestPairing(projectRoot: root)
            let created = try pairing.createCounterpart(for: missing.pair)
            let document = openDocument(at: created)
            assign(document, role: missing.role)
            missingCounterpart = nil
            refreshTree()

            // Focus the new file — it is where the next keystroke goes, whether
            // that is writing the failing test or the code to satisfy it.
            if let index = openDocuments.firstIndex(where: { $0 === document }) {
                activeIndex = index
            }
            return document
        } catch {
            problems.append(Problem(
                summary: "Couldn't create \(missing.url.lastPathComponent)",
                detail: "\(error)"
            ))
            return nil
        }
    }

    private func refreshTree() {
        guard let root else { return }
        tree = FileTreeReader(exclusions: configuration.effectiveExclusions).root(at: root)
        // Tells expanded rows to re-read their own children, which replacing
        // `tree` alone cannot reach.
        treeRevision += 1
    }

    /// Whether closing this tab would discard unsaved work — the question the
    /// caller must ask before closing, so the human decides, not the code.
    public func closeWouldDiscardChanges(at index: Int) -> Bool {
        guard openDocuments.indices.contains(index) else { return false }
        return openDocuments[index].isDirty
    }

    /// Close a tab. Refuses to discard unsaved work unless told to.
    @discardableResult
    public func closeDocument(at index: Int, discardingChanges: Bool = false) -> Bool {
        guard openDocuments.indices.contains(index) else { return false }
        guard discardingChanges || !openDocuments[index].isDirty else { return false }

        // A closed document must not linger in a pane, or the split would show
        // a buffer no tab refers to.
        let closing = openDocuments[index]
        if productionDocument === closing { productionDocument = nil }
        if testDocument === closing { testDocument = nil }

        openDocuments.remove(at: index)

        // Keep the selection meaningful: stay put if a tab remains at this
        // position, otherwise step left, as every tabbed editor does.
        if openDocuments.isEmpty {
            activeIndex = nil
        } else if let current = activeIndex {
            activeIndex = min(current > index ? current - 1 : current,
                              openDocuments.count - 1)
        }
        return true
    }

    // MARK: Interpreter

    private func refreshInterpreters() {
        guard let root else {
            interpreterCandidates = []
            selectedInterpreter = nil
            return
        }
        interpreterCandidates = discovery.candidates(
            for: root, configured: configuration.interpreter
        )
        // The best proposal is pre-selected and shown; it is not hidden. The
        // rule is that the choice is always visible and overridable, not that
        // the user must make it before anything works.
        selectedInterpreter = interpreterCandidates.first
    }

    /// Choose an interpreter and remember it, so the choice survives reopening.
    public func selectInterpreter(_ interpreter: DiscoveredInterpreter) throws {
        selectedInterpreter = interpreter
        guard let root else { return }

        // Store a project-relative path when the interpreter lives inside the
        // project, so a committed config still works after a clone.
        let path = interpreter.url.path.hasPrefix(root.path + "/")
            ? String(interpreter.url.path.dropFirst(root.path.count + 1))
            : interpreter.url.path

        configuration.interpreter = .init(kind: interpreter.kind, path: path)
        try configuration.save(to: ProjectPaths(root: root))
    }

    public func dismissProblem(_ problem: Problem) {
        problems.removeAll { $0.id == problem.id }
    }

    /// What an agent connected over MCP is allowed to reach: the open tabs and
    /// nothing else. Declared here rather than in the agent module so the
    /// dependency runs one way — the session knows nothing about MCP.
    public var agentDocuments: [TextDocument] { openDocuments }

    /// Surface a failure the user needs to see.
    ///
    /// Save failures especially: a debounced save that fails quietly means
    /// typing for ten minutes with nothing reaching disk, which is the worst
    /// outcome this design can produce.
    public func reportProblem(summary: String, detail: String) {
        problems.append(Problem(summary: summary, detail: detail))
    }
}
