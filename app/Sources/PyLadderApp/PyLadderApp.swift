import SwiftUI
import AppKit
import PyLadderKit
import PyLadderProject

/// Promotes the process to a regular foreground app on launch.
///
/// A SwiftPM executable (no Info.plist / LSUIElement) starts as a background
/// "accessory": its `WindowGroup` window exists but macOS gives it no Dock icon
/// and never brings it forward, so it looks like nothing launched. Setting the
/// activation policy to `.regular` and activating makes the window visible and
/// focusable. (In a bundled `.app`, the Info.plist does this; unbundled, we must.)
final class AppActivator: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // A bundled .app gets this from its Info.plist and is activated by
        // Launch Services in the normal way. Forcing it there would yank focus
        // from whatever the user is doing — which matters because the app is
        // now installed and launched like any other, not started from a
        // terminal that was already frontmost.
        if Bundle.main.bundleIdentifier == nil {
            NSApp.setActivationPolicy(.regular)
            NSApp.activate(ignoringOtherApps: true)
        }
        // Open close to full screen — programming needs room, and more panels
        // (sidebar destinations) are coming. Zoom to the visible frame.
        if let window = NSApp.windows.first, let screen = window.screen ?? NSScreen.main {
            window.setFrame(screen.visibleFrame, display: true, animate: false)
        }
    }

    // macOS state restoration would re-open the PREVIOUS session's window in
    // addition to the WindowGroup's fresh one — two windows appearing one after
    // the other at launch, and the restored one could steal key status so the
    // editor's focus call landed in the wrong window. This app has a single
    // window with no per-window state worth restoring, so opt out entirely.
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { false }
    func applicationShouldRestoreApplicationState(_ app: NSApplication, coder: NSCoder) -> Bool { false }

    /// A reflexive ⌘Q must not silently discard someone's unsaved work.
    @MainActor
    func applicationShouldTerminate(
        _ sender: NSApplication
    ) -> NSApplication.TerminateReply {
        UnsavedWorkGuard.shared.shouldTerminate()
    }
}

/// Composition root: the single window hosting the live typing session.
///
/// The app is a thin observer/composition shell over `PyLadderKit`. This entry
/// point is its ONLY glue to the package's clients (cadence's `FleetModel`
/// convention): it constructs the concrete `SidecarClient` and `FileSink`, wires
/// them into the headless `TypingSession` brain, launches the sidecar warm at
/// startup, and hands the session to the view. No business logic lives here or
/// in any view — capture math, grading, FSRS, and DataPoint export all live in
/// the package behind the `Sidecar` and `DataSink` seams.
@main
struct PyLadderApp: App {
    @NSApplicationDelegateAdaptor(AppActivator.self) private var activator
    /// The concrete clients the package exposes: one reliability-owning
    /// sidecar per language (each launches `uv run pyladderd --language <id>`)
    /// and the JSONL export sink (sole writer of `pyladder-points.jsonl`).
    @State private var languages = LanguageSelection()

    var body: some Scene {
        WindowGroup {
            AppShell(languages: languages)
                .frame(minWidth: 900, minHeight: 640)
                // Not `application(_:open:)` on the adaptor delegate: under the
                // SwiftUI lifecycle SwiftUI's own delegate takes that call and
                // delivers the URLs here instead, so the adaptor never sees it
                // (verified: Finder launched the app and nothing arrived).
                .onOpenURL { url in OpenFileRequests.shared.receive([url]) }
                // Without this a file from Finder opens a SECOND window (WindowGroup
                // spawns one per external event); this makes the window that is
                // already open claim the event instead.
                .handlesExternalEvents(preferring: ["*"], allowing: ["*"])
                .task {
                    // Launch the sidecar warm so the first atom loads without
                    // paying startup latency; a launch failure surfaces as a
                    // typed `.failed` phase on the first `nextAtom`.
                    try? await languages.client.start()
                }
        }
        .windowResizability(.contentMinSize)
    }
}
