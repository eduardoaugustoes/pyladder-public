import AppKit
import Foundation
import Testing
@testable import PyLadderMarkdown

/// What these tests protect.
///
/// A table renders through `NSTextAttachmentViewProvider`, which **only TextKit 2
/// calls**. Under TextKit 1 the provider is never asked for a view and AppKit
/// draws a generic document icon in its place — the table silently disappears and
/// clicking it does nothing.
///
/// The downgrade is one property away: reading `NSTextView.layoutManager` once
/// switches the view to TextKit 1 permanently and without a warning. It is a
/// *read*, not a write, so it looks harmless at the call site. Measured on this
/// machine, every other property the preview sets — `isEditable`,
/// `textContainerInset`, `maxSize`, even `.textStorage` and `.textContainer` —
/// leaves TextKit 2 intact; only `.layoutManager` does this.
///
/// These tests pin the invariant rather than the caller, because the next
/// accidental `.layoutManager` read will come from code that does not exist yet.
@MainActor
@Suite("TextKit 2 survives the preview's configuration")
struct TextKitTwoTests {

    /// The preview pane's setup, mirrored from `ProjectsScreen`.
    private func configuredPreview() -> NSTextView {
        let textView = NSTextView()
        textView.isEditable = false
        textView.drawsBackground = false
        textView.textContainerInset = NSSize(width: 16, height: 14)
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.maxSize = NSSize(
            width: CGFloat.greatestFiniteMagnitude,
            height: CGFloat.greatestFiniteMagnitude
        )
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.size = NSSize(
            width: 0, height: CGFloat.greatestFiniteMagnitude
        )
        textView.isSelectable = true
        return textView
    }

    @Test("the preview's configuration leaves TextKit 2 in place")
    func previewKeepsTextKitTwo() {
        let textView = configuredPreview()

        #expect(textView.textLayoutManager != nil,
                "TextKit 2 must survive configuration, or table attachments render as a placeholder icon")
    }

    @Test("setting rendered content keeps TextKit 2")
    func settingContentKeepsTextKitTwo() {
        let textView = configuredPreview()
        let rendered = MarkdownRenderer().render("""
        Intro.

        | a | b |
        | --- | --- |
        | 1 | 2 |
        """)
        textView.textStorage?.setAttributedString(rendered)

        #expect(textView.textLayoutManager != nil,
                "assigning content must not downgrade the view")
    }

    /// The regression that shipped: `MarkdownScrollLock` read `.layoutManager` to
    /// reach TextKit 1 glyph APIs, which downgraded the preview and made every
    /// table in the document render as a placeholder icon.
    @Test("reading layoutManager is what downgrades a view")
    func readingLayoutManagerDowngrades() {
        let textView = configuredPreview()
        #expect(textView.textLayoutManager != nil, "starts on TextKit 2")

        _ = textView.layoutManager

        #expect(textView.textLayoutManager == nil,
                "this is the trap: one read moves the view to TextKit 1 for good")
    }
}
