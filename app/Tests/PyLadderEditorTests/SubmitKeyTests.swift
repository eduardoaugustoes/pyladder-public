import Foundation
import AppKit
import Testing
@testable import PyLadderEditor

/// ⌘↵ submits and Return inserts a newline. The bug these tests exist to
/// prevent is the two decisions being made from different information.
///
/// `doCommand(by:)` used to ask `NSApp.currentEvent` whether Command was held.
/// That asks what the application is dispatching at this instant, which is not
/// the same question as what key produced this command. When the two disagreed,
/// a plain Return took the submit branch: `onSubmit` fired and `super.doCommand`
/// never ran, so no newline reached the text.
///
/// The damage was silent because auto-indent runs on its own path and still
/// applied. The stored source came out as `heappop(self.heap)\t\treturn item` —
/// indentation present, newline missing — which the editor draws as two lines
/// and Python parses as one, reporting `invalid syntax` on a line the learner
/// could see was correct. Measured in the live database before the fix: 4 of
/// 201 failed attempts carried this signature (A114, A57, A128, A184).
@Suite("The Return key")
@MainActor
struct SubmitKeyTests {

    private func makeSurface() -> TextSurface {
        let (_, surface) = TextSurface.make()
        surface.string = "def f():"
        surface.setSelectedRange(NSRange(location: surface.string.count, length: 0))
        return surface
    }

    /// `keyCode` 36 is Return.
    private func returnKey(command: Bool) throws -> NSEvent {
        let flags: NSEvent.ModifierFlags = command ? [.command] : []
        let event: NSEvent? = NSEvent.keyEvent(
            with: NSEvent.EventType.keyDown,
            location: NSPoint.zero,
            modifierFlags: flags,
            timestamp: TimeInterval(0),
            windowNumber: 0,
            context: nil as NSGraphicsContext?,
            characters: "\r",
            charactersIgnoringModifiers: "\r",
            isARepeat: false,
            keyCode: 36
        )
        return try #require(event)
    }

    private func press(_ surface: TextSurface, command: Bool) throws {
        surface.keyDown(with: try returnKey(command: command))
    }

    @Test("a plain Return inserts a newline, and does not submit")
    func plainReturnInsertsNewline() throws {
        let surface = makeSurface()
        var submitted = false
        surface.onSubmit = { submitted = true }

        try press(surface, command: false)

        #expect(submitted == false)
        #expect(surface.string.contains("\n"),
                "Return must reach the text as a newline; without it the next line is jammed onto this one and Python sees invalid syntax")
    }

    @Test("⌘↵ submits, and does not insert a newline")
    func commandReturnSubmits() throws {
        let surface = makeSurface()
        var submitted = false
        surface.onSubmit = { submitted = true }

        try press(surface, command: true)

        #expect(submitted)
        #expect(surface.string.contains("\n") == false)
    }

    /// The regression itself. A ⌘↵ submit followed by a plain Return is the
    /// exact sequence that lost a newline: the first keystroke left Command
    /// looking held, and the second was misread as another submit.
    @Test("a Return right after ⌘↵ still inserts its newline")
    func returnAfterCommandReturnIsNotSwallowed() throws {
        let surface = makeSurface()
        var submits = 0
        surface.onSubmit = { submits += 1 }

        try press(surface, command: true)
        try press(surface, command: false)

        #expect(submits == 1, "only the ⌘↵ keystroke may submit")
        #expect(surface.string.contains("\n"),
                "the plain Return that follows a submit must still insert its newline — this is the swallowed-newline regression")
    }

    /// Guards the decision's source. The old code read modifier state during
    /// `doCommand`, so a newline command that no keystroke produced —
    /// autocorrect, a menu item, a scripted edit — could be read as a submit if
    /// Command happened to look held. It must insert, never submit.
    @Test("a newline command with no ⌘↵ keystroke inserts rather than submits")
    func commandWithoutKeystrokeInserts() throws {
        let surface = makeSurface()
        var submitted = false
        surface.onSubmit = { submitted = true }

        surface.doCommand(by: #selector(NSTextView.insertNewline(_:)))

        #expect(submitted == false)
        #expect(surface.string.contains("\n"))
    }

    /// Typing is untouched. A ⌘-chord that is not Return must reach `super`,
    /// or the fix would break selection, copy, and every other binding.
    @Test("a ⌘ chord that is not Return is not intercepted")
    func otherCommandChordsPassThrough() throws {
        let surface = makeSurface()
        var submitted = false
        surface.onSubmit = { submitted = true }

        let flags: NSEvent.ModifierFlags = [.command]
        let aKey: NSEvent? = NSEvent.keyEvent(
            with: NSEvent.EventType.keyDown,
            location: NSPoint.zero,
            modifierFlags: flags,
            timestamp: TimeInterval(0),
            windowNumber: 0,
            context: nil as NSGraphicsContext?,
            characters: "a",
            charactersIgnoringModifiers: "a",
            isARepeat: false,
            keyCode: 0
        )
        surface.keyDown(with: try #require(aKey))

        #expect(submitted == false)
    }
}
