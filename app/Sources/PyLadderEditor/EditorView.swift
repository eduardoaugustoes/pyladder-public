import SwiftUI
import AppKit

/// EditorView — the SwiftUI seam of the editor component.
///
/// This is the ONE assembling piece the caller touches. It takes an
/// ``EditorConfiguration`` and an `onEvent` sink and wires the three hidden
/// doer-siblings — ``TextSurface`` (owns the text), ``EditObserver`` (emits edit
/// events), ``Highlighter`` (decorates) — behind that shallow interface. The
/// caller never sees NSTextView, NSTextStorage, or the observer.
public struct EditorView: NSViewRepresentable {
    private let configuration: EditorConfiguration
    private let onEvent: (EditorEvent) -> Void
    /// Provider for highlighting. Chosen by the configuration's language unless
    /// the caller supplies one.
    private let tokenProvider: TokenProvider

    public init(
        configuration: EditorConfiguration,
        tokenProvider: TokenProvider? = nil,
        onEvent: @escaping (EditorEvent) -> Void
    ) {
        self.configuration = configuration
        self.onEvent = onEvent
        self.tokenProvider = tokenProvider ?? configuration.language.makeTokenProvider()
    }

    public func makeCoordinator() -> Coordinator {
        Coordinator(onEvent: onEvent, highlightingEnabled: configuration.highlighting,
                    tokenProvider: tokenProvider, captureTiming: configuration.captureTiming)
    }

    public func makeNSView(context: Context) -> NSScrollView {
        let (scroll, surface) = TextSurface.make()
        surface.string = configuration.initialText
        surface.onSubmit = { [onEvent] in onEvent(.submitted) }
        surface.delegate = context.coordinator
        context.coordinator.attach(to: surface)
        // Launch focused: put the caret in the editor so the user types
        // immediately, no click required. The view is not yet in a window when
        // makeNSView returns, so focusing is deferred and retried across runloop
        // ticks until it verifiably takes (see focusWhenReady). Bounded so it can
        // never spin.
        FocusTrace.log("makeNSView — starting focus (\(Self.focusAttempts) attempts)")
        Self.focusWhenReady(surface, attemptsLeft: Self.focusAttempts)
        return scroll
    }

    /// How many times focus may retry before giving up. 20 × retryInterval gives a
    /// generous settling window after an atom-transition rebuild.
    private static let focusAttempts = 20
    /// Delay between focus attempts. Must be > 0 so each retry lands on a LATER
    /// runloop pass (see focusWhenReady) — the whole bug was retries firing in one
    /// tick. ~30ms is imperceptible yet spans the view→window attachment.
    private static let retryInterval: TimeInterval = 0.03

    /// Drive the surface to first responder, retrying across runloop ticks until
    /// it actually sticks. Focus can silently fail for several reasons that all
    /// resolve a tick or two later, so a one-shot attempt is unreliable:
    ///   * the view isn't in a window yet (right after makeNSView / an atom rebuild),
    ///   * the window isn't key yet (at launch, or returning from another app) —
    ///     `makeFirstResponder` on a non-key window gives no visible caret, so we
    ///     make the window key first,
    ///   * `makeFirstResponder` returns false because the field editor isn't ready.
    /// So each tick we (re)assert focus and CHECK it took (`window.firstResponder`
    /// resolves to the surface's field editor); we stop only once verified, or when
    /// the bounded attempts run out.
    private static func focusWhenReady(_ surface: TextSurface?, attemptsLeft: Int) {
        let attempt = Self.focusAttempts - attemptsLeft + 1
        // Retry after a real delay, NOT with a bare `async`: a bare re-queue drains
        // all attempts within the SAME runloop tick (they all ran at t=…299 in the
        // trace), so 20 tries burned out in <1ms while the view was still not in a
        // window. A ~30ms gap lands each attempt on a LATER pass, giving SwiftUI
        // time to attach the view to its window and settle the responder chain.
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.retryInterval) { [weak surface] in
            guard let surface else {
                FocusTrace.log("attempt \(attempt): surface deallocated — abort")
                return
            }
            guard attemptsLeft > 0 else {
                FocusTrace.log("attempt \(attempt): OUT OF ATTEMPTS — gave up unfocused")
                return
            }
            guard let window = surface.window else {
                FocusTrace.log("attempt \(attempt): no window yet — retry")
                focusWhenReady(surface, attemptsLeft: attemptsLeft - 1)
                return
            }
            let wasKey = window.isKeyWindow
            let before = describe(window.firstResponder)
            // Assert first responder WITHIN the window. Do NOT force the window to
            // become key (that would yank focus away from another app the user is
            // deliberately using); if it isn't key, the OS delivers focus once the
            // window activates, and we just record that we couldn't verify yet.
            let made = window.makeFirstResponder(surface)
            let after = describe(window.firstResponder)
            let ok = isFocused(surface, in: window)
            FocusTrace.log(
                "attempt \(attempt): key=\(wasKey) makeFirstResponder=\(made) "
                + "focused=\(ok) before=[\(before)] after=[\(after)]"
            )
            if !ok {
                focusWhenReady(surface, attemptsLeft: attemptsLeft - 1)
            }
        }
    }

    /// A short label for a responder, for the focus trace.
    private static func describe(_ responder: NSResponder?) -> String {
        guard let responder else { return "nil" }
        return "\(type(of: responder))"
    }

    /// True when `surface` holds the keyboard: it is the window's first responder,
    /// or (an NSTextView delegates editing to a shared field editor) the responder
    /// is that field editor delegating back to `surface`.
    private static func isFocused(_ surface: TextSurface, in window: NSWindow) -> Bool {
        let responder = window.firstResponder
        if responder === surface { return true }
        if let textView = responder as? NSTextView,
           textView.delegate === surface.delegate {
            return true
        }
        return false
    }

    public func updateNSView(_ scroll: NSScrollView, context: Context) {
        // Deliberately does NOT push text on every render — that was the old bug.
        // Text flows OUT of the view. (Reset-between-exercises is a caller concern
        // handled by re-creating the view via SwiftUI identity, not by mirroring in.)
        //
        // Wrap mode is the exception, and is not a violation of that rule: it is
        // how the text is PRESENTED, never what it says. Pushing it here is what
        // lets the toggle take effect on an editor that is already on screen.
        guard let surface = scroll.documentView as? TextSurface else { return }
        surface.applyWrapMode(configuration.wrapsLines ? .wrap : .scroll, scroll: scroll)
    }

    public static func dismantleNSView(_ scroll: NSScrollView, coordinator: Coordinator) {
        coordinator.detach()
    }

    /// Bridges the three hidden siblings to the `onEvent` sink. Conforms to
    /// `NSTextViewDelegate` to observe text changes (source of truth out) and owns
    /// the `EditObserver` (edit events) and `Highlighter` (decoration).
    public final class Coordinator: NSObject, NSTextViewDelegate {
        private let onEvent: (EditorEvent) -> Void
        private let highlightingEnabled: Bool
        private let captureTiming: Bool
        private let highlighter: Highlighter
        private var observer: EditObserver?
        private weak var surface: TextSurface?

        init(onEvent: @escaping (EditorEvent) -> Void, highlightingEnabled: Bool,
             tokenProvider: TokenProvider, captureTiming: Bool) {
            self.onEvent = onEvent
            self.highlightingEnabled = highlightingEnabled
            self.captureTiming = captureTiming
            self.highlighter = Highlighter(provider: tokenProvider)
        }

        func attach(to surface: TextSurface) {
            self.surface = surface
            if captureTiming, let storage = surface.textStorage {
                // Text-storage editing callbacks arrive on the main thread, so the
                // emit runs main-actor already — no dispatch, no data race.
                let observer = EditObserver(
                    now: { ProcessInfo.processInfo.systemUptime },
                    emit: { [weak self] edit in self?.onEvent(.edit(edit)) }
                )
                storage.delegate = observer
                self.observer = observer
            }
        }

        func detach() {
            surface?.textStorage?.delegate = nil
            observer = nil
        }

        // Text changed → report the current full text (source of truth), then
        // re-highlight in a separate settled pass (no-op at v1).
        public func textDidChange(_ notification: Notification) {
            guard let surface else { return }
            onEvent(.textChanged(surface.currentText))
            if highlightingEnabled, let storage = surface.textStorage {
                highlighter.apply(to: storage)
            }
        }
    }
}

// MARK: - Focus diagnostics

/// A lightweight trace for the editor-focus lifecycle, so the caret-not-focused
/// bug can be observed step-by-step rather than guessed at. Writes each event to
/// the unified log (visible in Console.app / `log stream`) AND appends it to a
/// file under the temp dir, timestamped, so a whole session's focus evolution can
/// be read back at once. Gated on an env var so it's silent in normal use.
enum FocusTrace {
    /// Enable by launching with PYLADDER_FOCUS_TRACE=1.
    static let enabled = ProcessInfo.processInfo.environment["PYLADDER_FOCUS_TRACE"] == "1"

    static let fileURL = FileManager.default.temporaryDirectory
        .appendingPathComponent("pyladder-focus-trace.log")

    private static let queue = DispatchQueue(label: "pyladder.focustrace")

    static func log(_ message: String) {
        guard enabled else { return }
        queue.async {
            let line = "\(stamp()) \(message)\n"
            FileHandle.standardError.write(Data(line.utf8))
            if let handle = try? FileHandle(forWritingTo: fileURL) {
                handle.seekToEndOfFile()
                handle.write(Data(line.utf8))
                try? handle.close()
            } else {
                try? line.data(using: .utf8)?.write(to: fileURL)
            }
        }
    }

    private static func stamp() -> String {
        let now = Date().timeIntervalSince1970
        return String(format: "%.3f", now.truncatingRemainder(dividingBy: 100_000))
    }
}
