import SwiftUI
import PyLadderKit

/// The Typing subject's Progress lens — the "where am I / what's my next
/// challenge / how far" screen. Renders the whole mix-ladder status the sidecar
/// computes: each unlocked key's level, its coverage toward the next level, the
/// per-partner transition diagnostic (which reach is still the wall), and a
/// plain-language "next up" banner.
///
/// The sidecar scheduler is the authority — this view computes NO levels or
/// coverage itself; it binds to `PslProgress` verbatim.
struct PslProgressView: View {
    @State private var model: PslProgressModel

    init(sidecar: any Sidecar) {
        _model = State(initialValue: PslProgressModel(sidecar: sidecar))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                switch model.phase {
                case .loading:
                    loadingView
                case .loaded(let progress):
                    if progress.totalDrills == 0 {
                        emptyState(progress)
                    } else {
                        loadedView(progress)
                    }
                case .failed(let message):
                    failureView(message)
                }
            }
            .padding(40)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .task { await model.load() }
    }

    // MARK: States

    private var loadingView: some View {
        HStack { Spacer(); ProgressView().controlSize(.large); Spacer() }
            .frame(maxHeight: .infinity)
            .padding(.top, 120)
    }

    private func emptyState(_ progress: PslProgress) -> some View {
        VStack(spacing: 12) {
            Image(systemName: "keyboard")
                .font(.system(size: 42, weight: .light))
                .foregroundStyle(ProgressPalette.subtle)
            Text("Your ladder is empty")
                .font(.system(size: 20, weight: .bold, design: .rounded))
            Text(progress.nextUp)
                .font(.system(size: 14, weight: .medium, design: .rounded))
                .foregroundStyle(ProgressPalette.subtle)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 100)
    }

    private func failureView(_ message: String) -> some View {
        VStack(spacing: 8) {
            Text("Couldn't load progress")
                .font(.system(size: 18, weight: .bold, design: .rounded))
            Text(message)
                .font(.system(size: 13, design: .monospaced))
                .foregroundStyle(ProgressPalette.subtle)
                .multilineTextAlignment(.center)
            Button("Retry") { Task { await model.load() } }
                .padding(.top, 6)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 100)
    }

    // MARK: Loaded

    private func loadedView(_ progress: PslProgress) -> some View {
        VStack(alignment: .leading, spacing: 24) {
            summaryHeader(progress)
            nextChallengeBanner(progress)
            VStack(alignment: .leading, spacing: 12) {
                Text("YOUR KEYS")
                    .font(.system(size: 11, weight: .heavy, design: .rounded))
                    .tracking(1.4)
                    .foregroundStyle(ProgressPalette.subtle)
                ForEach(progress.keys) { key in
                    KeyProgressRow(key: key, focus: progress.focus)
                }
            }
        }
    }

    private func summaryHeader(_ progress: PslProgress) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("Typing progress")
                .font(.system(size: 26, weight: .heavy, design: .rounded))
                .foregroundStyle(ProgressPalette.title)
            Text("\(progress.keysUnlocked) keys unlocked · \(progress.keysAtLevel2) at Level 2 · \(progress.totalDrills) drills")
                .font(.system(size: 14, weight: .medium, design: .rounded))
                .foregroundStyle(ProgressPalette.subtle)
        }
    }

    private func nextChallengeBanner(_ progress: PslProgress) -> some View {
        HStack(spacing: 16) {
            if let focus = progress.focus {
                KeyCap(glyph: focus, tint: ProgressPalette.accent, size: 54)
            } else {
                Image(systemName: "checkmark.seal.fill")
                    .font(.system(size: 40))
                    .foregroundStyle(ProgressPalette.pass)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text("NEXT CHALLENGE")
                    .font(.system(size: 11, weight: .heavy, design: .rounded))
                    .tracking(1.4)
                    .foregroundStyle(ProgressPalette.accent)
                Text(progress.nextUp)
                    .font(.system(size: 17, weight: .bold, design: .rounded))
                    .foregroundStyle(ProgressPalette.title)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
        }
        .padding(20)
        .background(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .fill(ProgressPalette.accent.opacity(0.12))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .strokeBorder(ProgressPalette.accent.opacity(0.35), lineWidth: 1)
                )
        )
    }
}

// MARK: - Per-key row

/// One key's rung: its glyph key-cap, level badge, the labelled coverage bar
/// toward the next level, a status line, and (expandable) the per-partner
/// transition diagnostic.
private struct KeyProgressRow: View {
    let key: PslKeyProgress
    let focus: String?
    @State private var expanded = false

    private var isFocus: Bool { key.glyph == focus }
    private var hasDetail: Bool { !key.transitions.isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: { if hasDetail { withAnimation(.easeOut(duration: 0.18)) { expanded.toggle() } } }) {
                rowHead
            }
            .buttonStyle(.plain)

            if expanded {
                transitionDetail
                    .padding(.top, 12)
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(16)
        .background(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(ProgressPalette.card)
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .strokeBorder(isFocus ? ProgressPalette.accent.opacity(0.5) : Color.clear, lineWidth: 1.5)
                )
        )
    }

    private var rowHead: some View {
        HStack(spacing: 16) {
            KeyCap(glyph: key.glyph, tint: levelTint, size: 44)
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text("Level \(key.level)")
                        .font(.system(size: 13, weight: .heavy, design: .rounded))
                        .foregroundStyle(levelTint)
                    Text(statusLine)
                        .font(.system(size: 12, weight: .medium, design: .rounded))
                        .foregroundStyle(ProgressPalette.subtle)
                    Spacer()
                    Text("\(key.drills) drills")
                        .font(.system(size: 11, weight: .medium, design: .rounded))
                        .foregroundStyle(ProgressPalette.subtle.opacity(0.7))
                    if hasDetail {
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(ProgressPalette.subtle)
                    }
                }
                CoverageBar(
                    covered: key.coveredPartners,
                    needed: key.neededPartners,
                    need: key.coverageNeed,
                    achieved: !key.climbing
                )
            }
        }
        .contentShape(Rectangle())
    }

    private var transitionDetail: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().opacity(0.4)
            ForEach(key.transitions) { t in
                HStack(spacing: 10) {
                    Text("\(key.glyph)\(t.partner)")
                        .font(.system(size: 14, weight: .bold, design: .monospaced))
                        .frame(width: 40, alignment: .leading)
                    Circle()
                        .fill(t.clean ? ProgressPalette.pass : ProgressPalette.caveat)
                        .frame(width: 8, height: 8)
                    Text(t.clean ? "clean" : "slow reach")
                        .font(.system(size: 12, weight: .semibold, design: .rounded))
                        .foregroundStyle(t.clean ? ProgressPalette.pass : ProgressPalette.caveat)
                        .frame(width: 80, alignment: .leading)
                    Spacer()
                    metric("\(Int(t.bestWordsPerMinute)) wpm")
                    metric("\(Int(t.accuracy * 100))%")
                    metric(t.reactionMilliseconds.map { "\(Int($0)) ms" } ?? "—",
                           highlight: t.slow)
                }
            }
        }
    }

    private func metric(_ text: String, highlight: Bool = false) -> some View {
        Text(text)
            .font(.system(size: 12, weight: .medium, design: .monospaced))
            .foregroundStyle(highlight ? ProgressPalette.caveat : ProgressPalette.subtle)
            .frame(width: 64, alignment: .trailing)
    }

    private var levelTint: Color {
        key.level >= 2 ? ProgressPalette.pass : ProgressPalette.accent
    }

    private var statusLine: String {
        if key.level >= 2 { return "Level \(key.level) ✓ — climbing" }
        if key.coverageHave == 0 { return "ready to mix" }
        return "mixing → Level \(key.level + 1)"
    }
}

// MARK: - Coverage bar

/// `need` segments; the first `covered.count` filled green (labelled with the
/// covered partner glyph), the rest outlined amber (labelled with the next
/// needed partner). The direct "how far to the next level" signal.
private struct CoverageBar: View {
    let covered: [String]
    let needed: [String]
    let need: Int
    /// When true the key just REACHED this level (not yet climbing the next):
    /// every segment shows a cleared partner, all filled — a completed
    /// achievement, never an unknown "?" target.
    var achieved: Bool = false

    private var segmentCount: Int {
        achieved ? max(covered.count, 1) : max(need, 1)
    }

    var body: some View {
        HStack(spacing: 6) {
            ForEach(0..<segmentCount, id: \.self) { i in
                segment(index: i)
            }
        }
    }

    private func segment(index i: Int) -> some View {
        let isFilled = achieved || i < covered.count
        let label: String
        if i < covered.count {
            label = covered[i]
        } else if achieved {
            label = ""
        } else {
            let neededIndex = i - covered.count
            label = neededIndex < needed.count ? needed[neededIndex] : "?"
        }
        return ZStack {
            RoundedRectangle(cornerRadius: 6, style: .continuous)
                .fill(isFilled ? ProgressPalette.pass.opacity(0.85) : Color.clear)
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .strokeBorder(isFilled ? Color.clear : ProgressPalette.caveat.opacity(0.5),
                                      lineWidth: 1.5)
                )
            Text(label)
                .font(.system(size: 12, weight: .bold, design: .monospaced))
                .foregroundStyle(isFilled ? Color.black.opacity(0.75) : ProgressPalette.caveat)
        }
        .frame(height: 26)
        .frame(maxWidth: .infinity)
    }
}

// MARK: - Key cap

private struct KeyCap: View {
    let glyph: String
    let tint: Color
    var size: CGFloat = 44

    var body: some View {
        Text(glyph)
            .font(.system(size: size * 0.5, weight: .bold, design: .monospaced))
            .foregroundStyle(tint)
            .frame(width: size, height: size)
            .background(
                RoundedRectangle(cornerRadius: size * 0.22, style: .continuous)
                    .fill(tint.opacity(0.15))
                    .overlay(
                        RoundedRectangle(cornerRadius: size * 0.22, style: .continuous)
                            .strokeBorder(tint.opacity(0.4), lineWidth: 1.5)
                    )
            )
    }
}

// MARK: - Loader model

/// Loads the progress snapshot once on appear. Reads the keyboard layout on the
/// main actor (Carbon TIS is main-thread-only, same constraint as PslSession)
/// before the sidecar call.
@MainActor
@Observable
final class PslProgressModel {
    enum Phase {
        case loading
        case loaded(PslProgress)
        case failed(String)
    }

    private(set) var phase: Phase = .loading
    private let sidecar: any Sidecar

    init(sidecar: any Sidecar) {
        self.sidecar = sidecar
    }

    func load() async {
        phase = .loading
        let keyboardLanguage = KeyboardLayout.currentLanguage
        do {
            let progress = try await sidecar.pslProgress(now: Date(), keyboardLanguage: keyboardLanguage)
            phase = .loaded(progress)
        } catch let error as SidecarError {
            phase = .failed("\(error)")
        } catch {
            phase = .failed("\(error)")
        }
    }
}

// MARK: - Palette (mirrors the app's typing surface)

private enum ProgressPalette {
    static let accent = Color(red: 0.45, green: 0.58, blue: 1.0)
    static let pass = Color(red: 0.36, green: 0.85, blue: 0.60)
    static let caveat = Color(red: 0.95, green: 0.70, blue: 0.30)
    static let title = Color.primary
    static let subtle = Color.secondary
    static let card = Color(nsColor: .controlBackgroundColor).opacity(0.9)
}

#Preview {
    PslProgressView(sidecar: ProgressPreviewSidecar())
        .frame(width: 760, height: 640)
}

/// Preview-only stub with a realistic mid-climb snapshot.
private struct ProgressPreviewSidecar: Sidecar {
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom { fatalError() }
    func grade(_ request: GradeRequest) async throws -> GradeResult { fatalError() }
    func review(_ request: ReviewRequest) async throws -> ReviewResult { fatalError() }
    func recordAttempt(_ request: RecordAttemptRequest) async throws {}
    func constellation(now: Date) async throws -> Constellation { Constellation(nodes: [], categories: [:]) }
    func reviewStats(now: Date) async throws -> ReviewStats { fatalError() }
    func lifetimeStats(now: Date) async throws -> LifetimeStats { fatalError() }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats { fatalError() }
    func ladder(now: Date) async throws -> [LadderRow] { [] }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError() }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError() }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError() }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress {
        PslProgress(
            totalDrills: 54, keysUnlocked: 5, keysAtLevel2: 0, requiredCoverage: 3,
            focus: "]", nextUp: "Clear ] mixed with ' and [ to reach Level 2.",
            keys: [
                PslKeyProgress(glyph: ".", level: 1, unlocked: true, drills: 13,
                               bestWordsPerMinute: 52, recentAccuracy: 1.0,
                               coveredPartners: [], neededPartners: [",", "'", "["],
                               coverage: [0, 3], transitions: []),
                PslKeyProgress(glyph: "]", level: 1, unlocked: true, drills: 35,
                               bestWordsPerMinute: 52, recentAccuracy: 0.97,
                               coveredPartners: ["."], neededPartners: ["'", "[", ","],
                               coverage: [1, 3], transitions: [
                                PslTransition(partner: ".", clean: true, bestWordsPerMinute: 52,
                                              reactionMilliseconds: 257, accuracy: 1.0, attempts: 29),
                                PslTransition(partner: "'", clean: false, slow: true, bestWordsPerMinute: 23,
                                              reactionMilliseconds: 647, accuracy: 1.0, attempts: 1),
                                PslTransition(partner: "[", clean: false, slow: true, bestWordsPerMinute: 20,
                                              reactionMilliseconds: 592, accuracy: 1.0, attempts: 1),
                               ]),
            ]
        )
    }
}
