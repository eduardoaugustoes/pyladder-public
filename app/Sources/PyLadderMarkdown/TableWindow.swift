import AppKit
import Foundation

/// Shows one table at full size in its own window.
///
/// The same `TableView` the preview embeds is reused here rather than a second
/// renderer, so the inline grid and the expanded one cannot drift apart. The
/// window is sized to the grid, capped to the visible screen.
@MainActor
public enum TableWindow {

    /// Held so the window is not deallocated the moment this returns.
    private static var open: [NSWindow] = []

    /// Space between the window's edge and the grid.
    ///
    /// A table pressed against the chrome reads as a screenshot of a table
    /// rather than a view of one; the margin is what makes it look placed.
    private static let margin: CGFloat = 24

    public static func show(_ table: MarkdownTable) {
        let grid = TableView(table: table)
        grid.showsExpandControl = false

        // The grid sits inside a padded container so the margin scrolls with it
        // rather than being eaten the moment the content overflows.
        let padded = NSView(frame: NSRect(
            origin: .zero,
            size: NSSize(
                width: grid.gridSize.width + margin * 2,
                height: grid.gridSize.height + margin * 2
            )
        ))
        grid.setFrameOrigin(NSPoint(x: margin, y: margin))
        padded.addSubview(grid)

        let scroll = NSScrollView()
        scroll.documentView = padded
        scroll.hasHorizontalScroller = true
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.borderType = .noBorder
        scroll.drawsBackground = false

        let visible = NSScreen.main?.visibleFrame.size
            ?? NSSize(width: 1200, height: 800)
        let size = NSSize(
            width: min(padded.frame.width, visible.width * 0.9),
            height: min(padded.frame.height, visible.height * 0.9)
        )

        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: size),
            styleMask: [.titled, .closable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "Table"
        window.titlebarAppearsTransparent = true
        window.contentView = scroll
        window.center()
        window.isReleasedWhenClosed = false
        window.makeKeyAndOrderFront(nil)

        open.append(window)
    }
}
