import Foundation
import Observation

/// The headless brain of the live typing screen: it drives the whole
/// atom → type → grade → review → export → advance lifecycle over the `Sidecar`
/// and `DataSink` seams, holding the observable state a view renders.
///
/// This is the app's ONLY glue to the package's clients (cadence's `FleetModel`
/// convention): the SwiftUI `TypingSessionView` is a thin observer that forwards
/// keystrokes and reads `phase`/`liveStats`/`streak` — it contains no logic.
/// Because the session depends only on the `Sidecar` and `DataSink` protocols
/// (not the concrete `SidecarClient`/`FileSink`), it is fully testable headlessly
/// with a scripted sidecar and an in-memory sink — no Python, no window.
///
/// Determinism: it never reads the wall clock itself. `loadNext` takes the `now`
/// and `seed` it should request an atom for, and keystroke offsets are computed
/// from an injected clock, so a test can replay an exact session.
@MainActor
@Observable
public final class TypingSession {
    /// Where the session is in its one-atom-at-a-time cycle. A view switches its
    /// whole layout on this; every transition is driven by the methods below.
    public enum Phase: Sendable, Equatable {
        /// No atom loaded yet (first launch or between loads).
        case idle
        /// Fetching the next atom from the sidecar.
        case loading
        /// An atom is presented and the user is typing it.
        case typing(Prompt)
        /// The attempt was graded; showing the verdict before advancing.
        case graded(Prompt, AttemptRecord, ReviewResult)
        /// A seam call failed. Carries the typed error for display + retry.
        case failed(SidecarError)
    }

    /// The concrete atom the user is drilling right now: everything the view
    /// needs to render the prompt and everything `grade`/`review` need to judge
    /// it. Distinct from `NextAtom` (the wire shape) so the view depends on a
    /// stable in-app type.
    public struct Prompt: Sendable, Equatable {
        public let atomID: Int
        public let text: String
        public let name: String
        public let value: AtomValue
        public let graderType: String
        /// Shown as a chip on the prompt card; empty means no chip.
        public let category: String
        public let retrievability: Double
        /// True only when this atom has never been reviewed. Kept distinct from
        /// `retrievability` because a just-reviewed atom also reads 1.0.
        public let isNew: Bool

        /// The stable, human-referenceable atom handle shown on the prompt card,
        /// e.g. `A004` — matches the `id` field in the curriculum JSON so the
        /// user can name a specific exercise ("fix A058") unambiguously.
        public var atomLabel: String {
            String(format: "A%03d", atomID)
        }
    }

    // MARK: Observable state (what the view renders)

    public private(set) var phase: Phase = .idle
    /// Live capture statistics, recomputed on every keystroke while typing.
    public private(set) var liveStats: CaptureStats = TypingSession.zeroStats
    /// Atoms passed in a row this session — the zero-to-hero climb meter.
    public private(set) var streak: Int = 0
    /// Total atoms attempted this session (passed or not).
    public private(set) var attempted: Int = 0
    /// Highest WPM reached on a PASSED atom this session — the fluency ceiling.
    public private(set) var bestWordsPerMinute: Double = 0

    // MARK: Dependencies (the two seams + a clock)

    private let sidecar: any Sidecar
    private let sink: any DataSink

    /// The sidecar this session drives — exposed so sibling screens (the Progress
    /// constellation) can query it without a second connection.
    public var connection: any Sidecar { sidecar }
    private let engine: CaptureEngine
    private let clock: @Sendable () -> Date
    private let calendar: Calendar
    /// The registry id its attempt records are stamped with.
    private let language: String

    /// Keystrokes recorded for the current atom, offset from the first one.
    private var keystrokes: [Keystroke] = []
    private var attemptStart: Date?

    public init(
        sidecar: any Sidecar,
        sink: any DataSink,
        engine: CaptureEngine = CaptureEngine(),
        calendar: Calendar = .current,
        clock: @escaping @Sendable () -> Date = { Date() },
        language: String = AttemptRecord.bareLanguage
    ) {
        self.sidecar = sidecar
        self.language = language
        self.sink = sink
        self.engine = engine
        self.calendar = calendar
        self.clock = clock
    }

    // MARK: Lifecycle

    /// Fetch the next unlocked+due atom and enter the typing phase for it.
    /// Resets per-atom capture state. `seed` defaults to a fresh value so each
    /// load drills a varied concrete prompt; tests pass a fixed seed.
    public func loadNext(seed: Int? = nil) async {
        phase = .loading
        resetCapture()
        let now = clock()
        let requestedSeed = seed ?? Int.random(in: 1...1_000_000)
        do {
            let atom = try await sidecar.nextAtom(now: now, seed: requestedSeed)
            phase = .typing(
                Prompt(
                    atomID: atom.atomID,
                    text: atom.prompt,
                    name: atom.name,
                    value: atom.value,
                    graderType: atom.graderType,
                    category: atom.category,
                    retrievability: atom.retrievability,
                    isNew: atom.isNew
                )
            )
        } catch let error as SidecarError {
            phase = .failed(error)
        } catch {
            phase = .failed(.launchFailed("\(error)"))
        }
    }

    /// Record one keystroke and refresh the live stats. Offsets are measured
    /// from the first keystroke of the current atom (parity with the trainer),
    /// so the first is always at offset 0. No-op unless we're in `typing`.
    public func record(_ token: Keystroke.Token) {
        guard case .typing = phase else { return }
        let now = clock()
        let start = attemptStart ?? now
        if attemptStart == nil { attemptStart = start }
        let offset = now.timeIntervalSince(start)
        keystrokes.append(Keystroke(offsetSeconds: offset, token: token))
        liveStats = engine.measure(keystrokes)
    }

    /// The current full text as reported by the editor — the SINGLE source of
    /// truth for what was typed, and what `submit` grades. Set from the editor's
    /// `textChanged` event, so cursor edits / selection / IME are honored exactly
    /// as the user made them (unlike the old append-only `reconstructText`).
    public private(set) var currentText: String = ""

    /// Update the graded text from the editor. Called on every `textChanged`.
    public func setText(_ text: String) {
        currentText = text
    }

    /// The text reconstructed from the observed keystroke stream. No longer the
    /// document — it is a PARITY UTILITY: tests assert it equals `currentText`,
    /// preserving the `<bs>`/`<nl>` wire-format the Python trainer shares.
    public var typedText: String {
        engine.reconstructText(keystrokes)
    }

    /// Grade the current attempt, advance FSRS, export the DataPoints, and move
    /// to the `graded` phase. The heavy lifting (grade → review → write) is the
    /// deep work the view never sees: it just awaits and re-renders on `phase`.
    public func submit() async {
        guard case .typing(let prompt) = phase else { return }
        // An empty editor is not an attempt: grading it would lapse the atom
        // for an answer never given. It happened three times, each time when
        // a ⌘↵ meant for something else reached Submit (see
        // `TypingSessionTests.emptySubmitIsIgnored`).
        guard !currentText.allSatisfy(\.isWhitespace) else { return }
        let now = clock()
        do {
            let grade = try await sidecar.grade(
                GradeRequest(
                    atomID: prompt.atomID,
                    source: currentText,
                    bindings: ["name": .string(prompt.name), "value": prompt.value]
                )
            )
            let record = AttemptRecord(
                atomIdentifier: String(prompt.atomID),
                prompt: prompt.text,
                keystrokes: keystrokes,
                grade: grade,
                ts: DataPoint.timestamp(for: now, calendar: calendar),
                language: language,
                engine: engine
            )
            let review = try await sidecar.review(
                ReviewRequest(
                    atomID: prompt.atomID,
                    grade: grade.passed ? Self.passRating : Self.lapseRating,
                    reviewDate: now
                )
            )
            // Persist the full attempt (source + bindings + timing) to the
            // sidecar's durable store — the visibility record that makes every
            // attempt, and any bad character in it, inspectable afterward.
            try await sidecar.recordAttempt(
                RecordAttemptRequest(
                    atomID: prompt.atomID,
                    source: currentText,
                    bindings: ["name": .string(prompt.name), "value": prompt.value],
                    ts: Self.iso8601.string(from: now),
                    wordsPerMinute: record.stats.wordsPerMinute,
                    corrections: record.stats.backspaceCount,
                    pauses: record.stats.pauses.count,
                    seconds: record.stats.seconds
                )
            )
            try sink.write(record.dataPoints())
            applyOutcome(record: record, grade: grade)
            phase = .graded(prompt, record, review)
        } catch let error as SidecarError {
            phase = .failed(error)
        } catch {
            phase = .failed(.launchFailed("\(error)"))
        }
    }

    /// Advance from the verdict to the next atom. A view calls this on the
    /// "Next" action after `graded`.
    public func advance(seed: Int? = nil) async {
        await loadNext(seed: seed)
    }

    /// Re-enter the SAME atom for a practice retry, without grading, scheduling,
    /// or recording anything. A view calls this on the "Try again" action after a
    /// `graded` verdict: the learner types the exact prompt once more (typically
    /// after reading a lesson) to cement the muscle memory. Because it touches no
    /// FSRS state and writes no attempt, it never counts toward "learned" — it is
    /// pure practice on the concrete prompt the verdict was shown for.
    public func retryCurrent() {
        guard case .graded(let prompt, _, _) = phase else { return }
        resetCapture()
        currentText = ""
        phase = .typing(prompt)
    }

    // MARK: Internals

    private func applyOutcome(record: AttemptRecord, grade: GradeResult) {
        attempted += 1
        if grade.passed {
            streak += 1
            bestWordsPerMinute = max(bestWordsPerMinute, record.stats.wordsPerMinute)
        } else {
            streak = 0
        }
    }

    private func resetCapture() {
        keystrokes = []
        attemptStart = nil
        liveStats = Self.zeroStats
        currentText = ""
    }

    /// FSRS ratings: a clean pass maps to "good" (3), a fail to "again" (1, a
    /// lapse) so the atom reschedules sooner. Kept simple for the v1 spine;
    /// "hard"/"easy" grading is a later refinement.
    private static let passRating = 3
    private static let lapseRating = 1

    /// Full ISO-8601 timestamp (with time) for the attempt record, so attempts
    /// are sub-day orderable — unlike the date-only DataPoint pool ts.
    nonisolated(unsafe) private static let iso8601: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter
    }()

    static let zeroStats = CaptureStats(
        seconds: 0,
        characterCount: 0,
        backspaceCount: 0,
        correctionPercent: 0,
        wordsPerMinute: 0,
        thinkingSeconds: 0,
        typingSeconds: 0,
        pauses: []
    )
}
