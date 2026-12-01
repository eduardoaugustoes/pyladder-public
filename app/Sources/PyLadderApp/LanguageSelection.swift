import SwiftUI
import PyLadderKit
import PyLadderLanguages
import PyLadderProject

/// Which language the screens talk to, and the session that goes with it.
///
/// Glue only: the registry, the pool and the remembered language are tested in
/// their own targets. This holds one `TypingSession` per language, built when
/// the language is first selected, so switching back finds the session where
/// it was left.
@MainActor
@Observable
final class LanguageSelection {
    let registry: LanguageRegistry
    private(set) var current: LanguageEntry
    private(set) var session: TypingSession
    /// RECALL is shared (spec §5.1): one router over every language's
    /// sidecar, whatever language is selected.
    let recallRouter: RecallRouter

    private let pool: SidecarPool
    private let sink: any DataSink
    private let lastLanguage: LastLanguage
    private var sessions: [String: TypingSession] = [:]

    init(
        registry: LanguageRegistry = .loadDefault(),
        pool: SidecarPool = SidecarPool(),
        sink: any DataSink = FileSink(),
        lastLanguage: LastLanguage = LastLanguage(suite: RecentProjects.defaultSuite)
    ) {
        let current = registry.initial(remembered: lastLanguage.id)
        let session = TypingSession(sidecar: pool.client(for: current.id), sink: sink, language: current.id)
        self.registry = registry
        self.pool = pool
        self.sink = sink
        self.lastLanguage = lastLanguage
        self.current = current
        self.session = session
        self.recallRouter = RecallRouter(languages: registry.languages.map(\.id), pool: pool)
        sessions[current.id] = session
    }

    /// The current language's client, for the warm start at launch.
    var client: SidecarClient { pool.client(for: current.id) }

    func select(_ id: String) {
        guard id != current.id, let entry = registry.entry(id: id) else { return }
        let session = sessions[id] ?? TypingSession(sidecar: pool.client(for: id), sink: sink, language: id)
        sessions[id] = session
        current = entry
        self.session = session
        lastLanguage.remember(id)
    }
}
