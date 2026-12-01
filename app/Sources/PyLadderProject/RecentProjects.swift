import Foundation

/// The projects you have opened, most recent first.
///
/// PyLadder keeps its own list rather than using
/// `NSDocumentController.recentDocumentURLs`. That API returns nothing here: a
/// SwiftPM executable has no bundle identifier, so AppKit has nowhere to persist
/// the list and silently keeps an empty one. The empty state looked like a
/// feature that had not been built, when in fact it had — into a bucket with no
/// bottom.
///
/// Paths that no longer exist are dropped on read rather than on write. A moved
/// or deleted project should disappear from the list the next time you look,
/// not linger until something happens to prune it.
public struct RecentProjects: Sendable {
    /// How many to remember. Long enough to cover what you actually switch
    /// between; short enough that the list stays scannable.
    public static let limit = 10

    private static let storageKey = "com.pyladder.recentProjects"

    /// PyLadder's own defaults domain — the shipped bundle's identifier.
    ///
    /// **Not `UserDefaults.standard`.** Without a bundle identifier — which a
    /// SwiftPM executable does not have — `.standard` keys off the *executable
    /// name*, so every binary gets a different store. That is not theoretical:
    /// the first version of this wrote recents under `swiftpm-testing-helper`
    /// when the tests ran and under `PyLadderApp` when the app ran, so the
    /// tests passed against a store the app never read and the list stayed
    /// visibly empty.
    ///
    /// The value has to be the *real* bundle id from `PyLadder.app`, not a
    /// plausible-looking one: pick a different string and the installed app
    /// writes its recents somewhere nothing else looks, which is the same bug
    /// wearing a different hat.
    public static let defaultSuite = "com.eduardoaugustoes.pyladder"

    /// Reached through a computed property rather than stored: `UserDefaults`
    /// is not `Sendable`, and holding one would make this type unusable across
    /// isolation domains for no benefit.
    private var defaults: UserDefaults {
        UserDefaults(suiteName: suite) ?? .standard
    }
    private let suite: String

    /// Whether temporary directories may be recorded.
    ///
    /// False in the app, so a test fixture can never reach the real list. True
    /// only for tests *of this type*, which necessarily use temp directories to
    /// stand in for projects.
    private let allowsTemporaryPaths: Bool

    /// - Parameters:
    ///   - suite: a defaults domain. Tests pass their own so they never write
    ///     into the real list.
    ///   - allowsTemporaryPaths: only tests of this type should pass `true`.
    public init(
        suite: String = RecentProjects.defaultSuite,
        allowsTemporaryPaths: Bool = false
    ) {
        self.suite = suite
        self.allowsTemporaryPaths = allowsTemporaryPaths
    }

    /// The remembered projects, newest first, excluding any that have vanished.
    public var urls: [URL] {
        let paths = defaults.stringArray(forKey: Self.storageKey) ?? []
        var seen = Set<String>()
        return paths.compactMap { path -> URL? in
            var isDirectory: ObjCBool = false
            guard FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory),
                  isDirectory.boolValue,
                  // Also filtered on read, so entries written before this
                  // existed clear themselves out rather than needing the user
                  // to know they are there.
                  allowsTemporaryPaths || !Self.isTemporary(URL(fileURLWithPath: path)),
                  seen.insert(path).inserted else { return nil }
            return URL(fileURLWithPath: path)
        }
    }

    /// Record a project as the most recently opened.
    ///
    /// Reopening something already in the list moves it to the front rather
    /// than adding it twice — the list is an ordering, not a log.
    ///
    /// Temporary directories are refused. Every test that opens a project was
    /// recording itself here, and with a ten-item cap that pushed real
    /// projects out entirely: the list looked empty on screen because
    /// everything in it was a deleted `/var/folders/…` fixture. Filtering at
    /// the source fixes it once rather than at fifty-six call sites, and
    /// nobody's actual project lives in the system temp directory.
    public func record(_ url: URL) {
        let resolved = url.resolvingSymlinksInPath()
        guard allowsTemporaryPaths || !Self.isTemporary(resolved) else { return }

        let path = resolved.path
        var paths = defaults.stringArray(forKey: Self.storageKey) ?? []
        // Drop anything that no longer qualifies before applying the cap.
        // Otherwise a dead entry keeps occupying one of the ten slots forever,
        // which is how a handful of stale fixtures crowded out every real
        // project.
        paths.removeAll {
            $0 == path
                || (!allowsTemporaryPaths && Self.isTemporary(URL(fileURLWithPath: $0)))
                || !FileManager.default.fileExists(atPath: $0)
        }
        paths.insert(path, at: 0)
        defaults.set(Array(paths.prefix(Self.limit)), forKey: Self.storageKey)
    }

    /// Whether a path lives somewhere the system will delete.
    static func isTemporary(_ url: URL) -> Bool {
        let path = url.resolvingSymlinksInPath().path
        let temporary = URL(fileURLWithPath: NSTemporaryDirectory())
            .resolvingSymlinksInPath().path
        return path.hasPrefix(temporary)
            || path.hasPrefix("/private/var/folders/")
            || path.hasPrefix("/var/folders/")
            || path.hasPrefix("/tmp/")
    }

    public func remove(_ url: URL) {
        let path = url.resolvingSymlinksInPath().path
        var paths = defaults.stringArray(forKey: Self.storageKey) ?? []
        paths.removeAll { $0 == path }
        defaults.set(paths, forKey: Self.storageKey)
    }

    public func clear() {
        defaults.removeObject(forKey: Self.storageKey)
    }
}
