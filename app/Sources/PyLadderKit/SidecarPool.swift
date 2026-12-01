import Foundation

/// One sidecar client per language (spec §5.2).
///
/// Each language has its own `pyladderd --language <id>` process, its own DB
/// and its own curriculum, so no RPC needs a language parameter. A client is
/// built the first time its language is asked for, and building one does not
/// launch it: `SidecarClient` launches on its first call.
@MainActor
public final class SidecarPool {
    private let launcherFor: (String) -> SidecarLauncher
    private var clients: [String: SidecarClient] = [:]

    /// - Parameter launcher: the launcher for a language id. Tests inject one;
    ///   the app uses `uv run pyladderd --language <id>` with cwd `sidecar/`.
    public init(
        launcher: @escaping (String) -> SidecarLauncher = { SidecarLauncher.pyladderd(language: $0) }
    ) {
        self.launcherFor = launcher
    }

    /// The launcher a language's client is built with.
    public func launcher(for language: String) -> SidecarLauncher {
        launcherFor(language)
    }

    /// The language's client, built on first use and reused after.
    public func client(for language: String) -> SidecarClient {
        if let client = clients[language] { return client }
        let client = SidecarClient(launcher: launcherFor(language))
        clients[language] = client
        return client
    }
}
