import Foundation

/// The headless brain for one Proprioceptive Symbol Ladder drill — the typing
/// trainer's counterpart to `TypingSession`. It fetches the next symbol to
/// drill, captures the keystroke stream (offsets from the first key, via an
/// injected clock so tests replay deterministically), and on submit sends the
/// stream to the sidecar for the server-computed verdict.
///
/// Reuses the proven capture stack (`Keystroke`) unchanged. Like
/// `TypingSession`, it never reads the wall clock itself: `record` timestamps
/// from `clock()`, so a scripted test drives exact timing with no Python and no
/// window.
@MainActor
@Observable
public final class PslSession {
    public enum Phase: Sendable, Equatable {
        case idle
        case loading
        /// Actively drilling the given target.
        case drilling(PslTarget)
        /// The submitted drill was graded; carries the server verdict.
        case graded(PslVerdict)
        case failed(SidecarError)
    }

    public private(set) var phase: Phase = .idle

    /// The per-symbol confidence [0,1] for the current target — drives the
    /// confidence bar. Refreshed from `pslSymbolStats` on load and after each
    /// submit (a cross-session stat, not a per-keystroke one).
    public private(set) var confidence: Double = 0

    /// The best adjusted WPM ever recorded on the current symbol, from the
    /// sidecar. Cross-session; refreshed alongside `confidence`. Distinct from
    /// confidence so the "best WPM" display shows a real number, not a proxy.
    public private(set) var bestWordsPerMinute: Double = 0

    /// How many drills recorded on the current symbol (from the sidecar).
    public private(set) var symbolDrills: Int = 0

    /// How far along the target row the caret sits — the count of correctly
    /// typed positions. Advances only on a correct key; the goal strip lights
    /// glyphs up to this index. The core live signal.
    public private(set) var cursor: Int = 0

    /// True immediately after a wrong key, so the view can flash the expected
    /// glyph red. Cleared on the next correct key or a backspace.
    public private(set) var lastKeyWrong: Bool = false

    /// Bumps once per drill entered — the view keys its key-capture surface on
    /// this so EVERY new drill (even same symbol) rebuilds the capture NSView and
    /// re-grabs first responder (fixes keystrokes not registering after ⌘↵).
    public private(set) var drillEpoch: Int = 0

    /// Total characters the current drill row asks for (the adaptive rep count).
    public var targetLength: Int { current?.target.count ?? 0 }

    /// Live accuracy [0,1] = correct keystrokes / total scored keystrokes. A
    /// backspace is neither correct nor a fresh error; wrong keys and their
    /// corrections lower it, mirroring how the sidecar will score the stream.
    public var liveAccuracy: Double {
        guard scoredKeys > 0 else { return 1 }
        return Double(correctKeys) / Double(scoredKeys)
    }

    private let sidecar: any Sidecar
    private let clock: @Sendable () -> Date

    /// The auto-finish spawned by completing a row. Exposed only so callers
    /// (tests, and any future view that needs to sequence after a drill) can
    /// await the transition instead of racing it.
    private(set) var finishTask: Task<Void, Never>?

    /// Wait for a completed row's grading to land. No-op when nothing is pending.
    public func settle() async {
        await finishTask?.value
    }

    private var keystrokes: [Keystroke] = []
    private var attemptStart: Date?
    private var current: PslTarget?
    private var drillCounter: Int = 0
    private var correctKeys: Int = 0
    private var scoredKeys: Int = 0

    public init(
        sidecar: any Sidecar,
        clock: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.sidecar = sidecar
        self.clock = clock
    }

    /// The sidecar this session drives — exposed so sibling screens can query it.
    public var connection: any Sidecar { sidecar }

    /// The target row (the adaptive-length run of the glyph). Empty when idle.
    public var targetText: String { current?.target ?? "" }

    /// Fetch the next symbol to drill and enter the drilling phase.
    public func start() async {
        phase = .loading
        resetCapture()
        do {
            // Read the keyboard layout HERE (PslSession is @MainActor) — the
            // Carbon detection is main-thread-only, so it must not run inside the
            // SidecarClient actor (that deadlocks the app).
            let keyboardLanguage = KeyboardLayout.currentLanguage
            let target = try await sidecar.pslNextTarget(keyboardLanguage: keyboardLanguage)
            current = target
            drillEpoch += 1
            phase = .drilling(target)
            await refreshConfidence(symbol: target.symbol)
        } catch let error as SidecarError {
            phase = .failed(error)
        } catch {
            phase = .failed(.launchFailed("\(error)"))
        }
    }

    /// Type one character. Scores it against the expected next glyph: correct →
    /// advance the caret and record the char; wrong → flag red, record the wrong
    /// char (accuracy absorbs it), caret stays. Auto-finishes when the row is
    /// completed. Natural typing — no submit. No-op unless drilling.
    public func typeKey(_ character: Character) {
        guard case .drilling(let target) = phase else { return }
        let goal = Array(target.target)
        guard cursor < goal.count else { return }
        stamp(.character(character))
        scoredKeys += 1
        if character == goal[cursor] {
            correctKeys += 1
            cursor += 1
            lastKeyWrong = false
            if cursor >= goal.count {
                // Held so a caller can await it. `typeKey` stays synchronous
                // because it is driven from a key handler, but the work it
                // spawns must be reachable: a test that cannot await this can
                // only sleep and hope, which is why this suite used to fail
                // roughly one run in three.
                finishTask = Task { await self.finish() }
            }
        } else {
            lastKeyWrong = true
        }
    }

    /// Backspace — the real correction reflex. Steps the caret back one (so the
    /// learner can re-attempt) and records the token; not counted as a fresh
    /// scored key. No-op unless drilling.
    public func deleteKey() {
        guard case .drilling = phase else { return }
        stamp(.backspace)
        if cursor > 0 { cursor -= 1 }
        lastKeyWrong = false
    }

    private func stamp(_ token: Keystroke.Token) {
        let now = clock()
        let start = attemptStart ?? now
        if attemptStart == nil { attemptStart = start }
        keystrokes.append(Keystroke(offsetSeconds: now.timeIntervalSince(start), token: token))
    }

    /// Auto-finish: record the completed row and surface the verdict. Called when
    /// the caret reaches the end of the target row.
    private func finish() async {
        guard case .drilling(let target) = phase else { return }
        drillCounter += 1
        let request = PslDrillRequest(
            drillID: "\(target.symbol)-\(Int(clock().timeIntervalSince1970))-\(drillCounter)",
            timestamp: clock(),
            symbol: target.symbol,
            target: target.target,
            keystrokes: keystrokes,
            level: target.level,
            active: target.active
        )
        do {
            let verdict = try await sidecar.pslRecordDrill(request)
            phase = .graded(verdict)
            await refreshConfidence(symbol: target.symbol)
        } catch let error as SidecarError {
            phase = .failed(error)
        } catch {
            phase = .failed(.launchFailed("\(error)"))
        }
    }

    /// Fetch the NEXT symbol (weakest-first) and drill it — the loop after a
    /// verdict. The trainer decides what to serve; the learner doesn't pick.
    public func next() async {
        await start()
    }

    private func refreshConfidence(symbol: String) async {
        guard let stats = try? await sidecar.pslSymbolStats(symbol: symbol) else { return }
        confidence = stats.mastered ? 1.0 : min(1.0, Double(stats.drills) / 6.0)
        bestWordsPerMinute = stats.bestAdjustedWordsPerMinute
        symbolDrills = stats.drills
    }

    private func resetCapture() {
        keystrokes = []
        attemptStart = nil
        cursor = 0
        correctKeys = 0
        scoredKeys = 0
        lastKeyWrong = false
    }
}
