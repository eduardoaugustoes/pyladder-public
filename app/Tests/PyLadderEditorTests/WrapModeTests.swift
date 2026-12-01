import Foundation
import AppKit
import Testing
@testable import PyLadderEditor

/// Wrap and horizontal scroll are each a SET of three coupled properties on the
/// text view and its container. The bug these tests exist to prevent is setting
/// one of the three and leaving the rest: the surface said it would not resize
/// horizontally, but its container was never told to track that width, so the
/// container kept its default infinite width and a long line neither wrapped nor
/// became reachable — it simply ran off the edge with nothing on screen to say
/// there was more text.
@Suite("Presenting a line too wide for the viewport")
@MainActor
struct WrapModeTests {

    private func makeSurface() -> (NSScrollView, TextSurface) {
        let (scroll, surface) = TextSurface.make()
        scroll.frame = NSRect(x: 0, y: 0, width: 400, height: 300)
        surface.string = String(repeating: "x", count: 400)
        return (scroll, surface)
    }

    @Test("a fresh editor wraps, so no line can leave the viewport unreachably")
    func defaultsToWrapping() throws {
        let (_, surface) = makeSurface()
        let container = try #require(surface.textContainer)
        #expect(container.widthTracksTextView)
        #expect(surface.isHorizontallyResizable == false)
    }

    @Test("wrapping bounds the container to the viewport width")
    func wrapBoundsTheContainer() throws {
        let (scroll, surface) = makeSurface()
        surface.applyWrapMode(.wrap, scroll: scroll)
        let container = try #require(surface.textContainer)

        #expect(container.widthTracksTextView)
        #expect(surface.isHorizontallyResizable == false)
        #expect(scroll.hasHorizontalScroller == false)
        // A wrapping container must be as wide as the viewport, never infinite.
        #expect(abs(container.size.width - scroll.contentSize.width) < 0.5)
    }

    @Test("scrolling gives the container room and a scroller to reach it")
    func scrollGivesRoomAndAScroller() throws {
        let (scroll, surface) = makeSurface()
        surface.applyWrapMode(.scroll, scroll: scroll)
        let container = try #require(surface.textContainer)

        #expect(container.widthTracksTextView == false)
        #expect(surface.isHorizontallyResizable)
        // Without a scroller the off-screen half of a long line is unreachable.
        #expect(scroll.hasHorizontalScroller)
        #expect(container.size.width > scroll.contentSize.width)
    }

    @Test("toggling back and forth leaves no half-applied state")
    func togglingIsClean() throws {
        let (scroll, surface) = makeSurface()
        for _ in 0..<3 {
            surface.applyWrapMode(.scroll, scroll: scroll)
            surface.applyWrapMode(.wrap, scroll: scroll)
        }
        let container = try #require(surface.textContainer)
        // The precise failure the old code shipped: tracking off AND resizable off.
        #expect(container.widthTracksTextView)
        #expect(surface.isHorizontallyResizable == false)
        // Tracking the view width while also growing to fit is contradictory.
        #expect(!(container.widthTracksTextView && surface.isHorizontallyResizable))
    }

    @Test("wrap is presentation, so the graded text stays byte-identical")
    func wrappingNeverAltersTheText() {
        let (scroll, surface) = makeSurface()
        let before = surface.string
        surface.applyWrapMode(.scroll, scroll: scroll)
        surface.applyWrapMode(.wrap, scroll: scroll)
        #expect(surface.string == before)
    }
}
