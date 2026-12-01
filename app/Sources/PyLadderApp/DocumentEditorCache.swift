import SwiftUI
import AppKit
import PyLadderEditor
import PyLadderDocument
import PyLadderLanguages

/// Keeps one live editor per open document, so switching panes or tabs does not
/// rebuild the text view.
///
/// This is what preserves cursor position and scroll offset across a switch —
/// **without** giving the editor a way to have text pushed into it. An earlier
/// design proposed a `restore(text:selection:)` call on `PyLadderEditor`; that
/// would have reopened the exact `textView.string = …` path the editor's own
/// interface forbids, the one that destroyed cursor, selection, and in-flight
/// accent composition before. Keeping the view alive means there is nothing to
/// restore, so no such API needs to exist.
///
/// The cost is one `NSScrollView` per open file, which is what every tabbed
/// editor pays and is bounded by how many tabs a person opens.
@MainActor
final class DocumentEditorCache {
    /// The language every editor in this cache is built for.
    private let profile: LanguageProfile
    private var editors: [ObjectIdentifier: NSScrollView] = [:]
    private var coordinators: [ObjectIdentifier: EditorTextCoordinator] = [:]

    init(profile: LanguageProfile) {
        self.profile = profile
    }

    /// The live editor for a document, creating it on first use.
    func editor(
        for document: TextDocument,
        onTextChanged: @escaping (String) -> Void
    ) -> (scroll: NSScrollView, coordinator: EditorTextCoordinator) {
        let key = ObjectIdentifier(document)
        if let scroll = editors[key], let coordinator = coordinators[key] {
            coordinator.onTextChanged = onTextChanged
            return (scroll, coordinator)
        }

        let coordinator = EditorTextCoordinator(profile: profile, onTextChanged: onTextChanged)
        let scroll = EditorHost.makeScrollView(
            initialText: document.text,
            profile: profile,
            coordinator: coordinator
        )
        editors[key] = scroll
        coordinators[key] = coordinator
        return (scroll, coordinator)
    }

    /// Show any text a document has that its editor does not.
    ///
    /// Called when a revision changes without the view having produced it —
    /// which in practice means an agent edited over MCP. A no-op when the two
    /// already agree, so it is safe to call on every change.
    func syncFromDocument(_ document: TextDocument) {
        coordinators[ObjectIdentifier(document)]?.applyExternalText(document.text)
    }

    /// Drop a closed document's editor. Not doing so would keep every file ever
    /// opened alive for the life of the window.
    func discard(_ document: TextDocument) {
        let key = ObjectIdentifier(document)
        coordinators[key]?.detach()
        editors.removeValue(forKey: key)
        coordinators.removeValue(forKey: key)
    }

    /// Keep only the documents still open, dropping the rest.
    func retainOnly(_ documents: [TextDocument]) {
        let live = Set(documents.map(ObjectIdentifier.init))
        for key in editors.keys where !live.contains(key) {
            coordinators[key]?.detach()
            editors.removeValue(forKey: key)
            coordinators.removeValue(forKey: key)
        }
    }
}

/// Puts an already-built `NSScrollView` into a SwiftUI hierarchy.
///
/// Deliberately does not own the view: the cache does, so SwiftUI rebuilding
/// this wrapper — which it does freely — cannot cost the user their cursor.
struct EditorHost: NSViewRepresentable {
    let scrollView: NSScrollView

    func makeNSView(context: Context) -> NSScrollView { scrollView }

    /// Nothing is pushed in on update. Text flows OUT of the view; that
    /// one-way shape is the editor's core invariant.
    func updateNSView(_ scrollView: NSScrollView, context: Context) {}
}

// MARK: - Building the real view

extension EditorHost {

    /// Build a code editor over a TextKit 2 text view.
    ///
    /// Never touches `.layoutManager`, whose first access silently and
    /// permanently downgrades the view to TextKit 1.
    @MainActor
    static func makeScrollView(
        initialText: String,
        profile: LanguageProfile,
        coordinator: EditorTextCoordinator
    ) -> NSScrollView {
        let container = NSTextContainer()
        let layoutManager = NSTextLayoutManager()
        let contentStorage = NSTextContentStorage()
        contentStorage.addTextLayoutManager(layoutManager)
        layoutManager.textContainer = container

        // The container must be told to grow with the text and to track the
        // view's width; without this the text view keeps whatever height it
        // was created with, so a long file is cut off at the bottom of the
        // viewport and never scrolls, and long lines run off the right edge
        // instead of wrapping. Both were visible before this was set.
        container.widthTracksTextView = true
        container.heightTracksTextView = false
        container.size = NSSize(
            width: 0, height: CGFloat.greatestFiniteMagnitude
        )

        let textView = CodeTextView(frame: .zero, textContainer: container, profile: profile)
        textView.onIndentSubstitution = { IndentNotice.shared.show() }
        textView.isRichText = false
        textView.font = .monospacedSystemFont(ofSize: 13, weight: .regular)
        textView.textColor = .labelColor
        textView.insertionPointColor = NSColor.controlAccentColor
        textView.backgroundColor = .clear
        textView.drawsBackground = false
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.minSize = NSSize(width: 0, height: 0)
        textView.maxSize = NSSize(
            width: CGFloat.greatestFiniteMagnitude,
            height: CGFloat.greatestFiniteMagnitude
        )
        textView.textContainerInset = NSSize(width: 10, height: 10)
        textView.allowsUndo = true
        // Code, not prose: the helpful substitutions that make writing English
        // pleasant make writing Python impossible — a smart quote is a syntax
        // error, and an em dash is not a minus sign.
        textView.isAutomaticQuoteSubstitutionEnabled = false
        textView.isAutomaticDashSubstitutionEnabled = false
        textView.isAutomaticTextReplacementEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false
        textView.isContinuousSpellCheckingEnabled = false
        textView.isGrammarCheckingEnabled = false

        textView.string = initialText
        textView.delegate = coordinator
        coordinator.attach(to: textView)

        let scroll = NSScrollView()
        scroll.documentView = textView
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = false
        scroll.drawsBackground = false
        scroll.autohidesScrollers = true
        // Without this the document view keeps its initial zero width, so
        // `widthTracksTextView` has nothing to track and wrapping never
        // happens.
        scroll.contentView.autoresizesSubviews = true

        // Line numbers, and a disclosure control on the lines that can fold.
        let gutter = FoldGutter(textView: textView, scrollView: scroll)
        gutter.coordinator = coordinator
        scroll.verticalRulerView = gutter
        scroll.hasVerticalRuler = true
        scroll.rulersVisible = true
        coordinator.gutter = gutter

        return scroll
    }

}

/// Observes the text view and reports what changed.
///
/// A top-level type, not nested in `EditorHost`: a type named `Coordinator`
/// inside an `NSViewRepresentable` is taken as its associated coordinator type,
/// and this view deliberately has none — it hosts a view the cache already owns.
@MainActor
final class EditorTextCoordinator: NSObject, NSTextViewDelegate {
    var onTextChanged: (String) -> Void
    private weak var textView: NSTextView?
    private let highlighter: CodeHighlighter

    // MARK: Folding

    private let foldFinder: FoldableRegionFinder
    private let foldDecorator = FoldingDecorator()
    private var folds = FoldState()
    private(set) var foldableRegions: [FoldableRegion] = []
    /// Redrawn whenever the regions or the folds change, so the disclosure
    /// controls always match what the text is doing.
    weak var gutter: FoldGutter?

    init(profile: LanguageProfile, onTextChanged: @escaping (String) -> Void) {
        self.onTextChanged = onTextChanged
        self.highlighter = CodeHighlighter(provider: profile.tokens())
        self.foldFinder = profile.folds
    }

    func attach(to textView: NSTextView) {
        self.textView = textView
        highlighter.applyAll(to: textView)
        refreshFolds()
        collapseFileDocstring()
    }

    /// Open a file with its module docstring already folded.
    ///
    /// A file-level docstring is prose about the file, and this editor's are
    /// long — thirty lines of design notes push the first line of actual code
    /// off the bottom of the screen, so opening a file shows an essay rather
    /// than the code. It stays one keystroke away in the gutter.
    ///
    /// Only the module docstring, and only at attach time. Folding every
    /// docstring would hide the one attached to the function being read, and
    /// re-applying this after an edit would fight the user every time they
    /// expanded it.
    private func collapseFileDocstring() {
        guard let region = FoldableRegion.fileDocstring(in: foldableRegions) else { return }
        folds.collapse(region)
        applyFolds()
    }

    func detach() {
        textView = nil
    }

    /// Moving the caret is not an edit, so nothing else repaints on it — but
    /// which bracket pair is worth showing depends on nothing else.
    func textViewDidChangeSelection(_ notification: Notification) {
        guard let textView else { return }
        highlighter.showBracketPair(in: textView)
    }

    func textDidChange(_ notification: Notification) {
        guard let textView else { return }
        // Guarded so a programmatic sync does not report itself back as a human
        // edit, which would bump the revision a second time and mark a document
        // dirty that the agent may have already saved.
        guard !isApplyingProgrammaticEdit else { return }
        onTextChanged(textView.string)
        // Folds first, highlighting second. The fold pass rewrites font and
        // colour over the ranges it owns, so running it after highlighting
        // would undo the colours that had just been applied to those lines.
        refreshFolds()
        highlighter.apply(to: textView)
        // After the syntax pass, which clears the range it repaints — the
        // bracket marks live in that same range and would vanish on the very
        // keystroke that typed the bracket.
        highlighter.showBracketPair(in: textView)
    }

    /// True while the view is being updated from the document rather than by
    /// typing.
    private var isApplyingProgrammaticEdit = false

    /// Show text the document has that the view does not.
    ///
    /// Text normally flows one way — out of the view — and that restraint is
    /// what fixed the editor's original cursor and IME bugs. An agent editing
    /// over MCP is the one case where it must flow the other way: the document
    /// changes without anybody typing, and without this the screen keeps
    /// showing the old text while the next keystroke overwrites the agent's
    /// work. That is the headline feature failing silently.
    ///
    /// Kept safe by three rules. It is a no-op unless the text genuinely
    /// differs, so ordinary typing never round-trips. It refuses while an
    /// input method is composing, because replacing the buffer mid-composition
    /// is what destroyed accented input before. And it restores the caret by
    /// offset rather than leaving it at zero, so an edit above the cursor does
    /// not throw the user to the top of the file.
    func applyExternalText(_ text: String) {
        guard let textView, textView.string != text else { return }
        guard !textView.hasMarkedText() else { return }

        let previousSelection = textView.selectedRange()
        let previousText = textView.string

        // Routed through the undo manager rather than assigning `.string`.
        // A whole-buffer assignment is not an undoable edit, so it discards the
        // stack — after an agent edit the user could not ⌘Z back past it, and
        // would lose the ability to undo their own earlier typing, not just the
        // agent's change.
        isApplyingProgrammaticEdit = true
        let whole = NSRange(location: 0, length: (previousText as NSString).length)
        if textView.shouldChangeText(in: whole, replacementString: text) {
            textView.textStorage?.replaceCharacters(in: whole, with: text)
            textView.didChangeText()
        } else {
            textView.string = text
        }
        isApplyingProgrammaticEdit = false

        // Keep the caret where it was, shifted by however much the text
        // changed. The arithmetic lives in PyLadderEditor so it can be tested —
        // an executable target cannot be imported by tests, and this is exactly
        // the kind of calculation that looks right and is off by one.
        textView.setSelectedRange(NSRange(
            location: CaretPreservation.restoredOffset(
                caret: previousSelection.location,
                from: previousText,
                to: text
            ),
            length: 0
        ))

        highlighter.applyAll(to: textView)
        refreshFolds()
    }

    /// Collapse or expand the region starting at a line, if there is one.
    func toggleFold(atLine line: Int) {
        guard let region = foldableRegions.first(where: { $0.startLine == line }) else {
            return
        }
        folds.toggle(region)
        applyFolds()
    }

    func isCollapsed(atLine line: Int) -> Bool {
        guard let region = foldableRegions.first(where: { $0.startLine == line }) else {
            return false
        }
        return folds.isCollapsed(region)
    }

    /// Re-find the foldable regions after an edit, dropping folds whose region
    /// no longer exists — keeping one would hide text nobody asked to hide.
    private func refreshFolds() {
        guard let textView else { return }
        foldableRegions = foldFinder.regions(in: textView.string)
        folds.reconcile(with: foldableRegions)
        applyFolds()
    }

    private func applyFolds() {
        guard let textView else { return }
        foldDecorator.apply(folds: folds, regions: foldableRegions, to: textView)
        gutter?.needsDisplay = true
    }
}
