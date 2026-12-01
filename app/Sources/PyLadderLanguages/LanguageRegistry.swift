import Foundation
import os

/// One language the app can show: the registry's entry joined to its compiled
/// profile.
public struct LanguageEntry: Sendable, Identifiable {
    public let id: String
    public let title: String
    /// An SF Symbol name.
    public let icon: String
    /// The sidebar sections the language offers, lowercase (`code`, `typing`, …).
    public let subjects: [String]
    public let profile: LanguageProfile

    /// Whether the sidebar shows `section` for this language.
    ///
    /// `nil` is Projects and Settings, and RECALL is shared across languages
    /// (spec §5.1): those are always shown. Every other section shows only when
    /// the language offers it — hidden, not greyed out (spec §6).
    public func shows(section: String?) -> Bool {
        guard let section = section?.lowercased() else { return true }
        return section == LanguageRegistry.sharedSection || subjects.contains(section)
    }
}

/// The languages the app can show, read from `curriculum/languages.json`.
///
/// The registry says what exists; the compiled profiles say what the app can
/// show. An id with no compiled profile is skipped and logged (spec §5.1), so a
/// language added on the sidecar side never crashes an older app.
public struct LanguageRegistry: Sendable {
    /// RECALL: shared by every language, never listed in `subjects`.
    static let sharedSection = "recall"

    /// The usable languages, in registry order. Never empty.
    public let languages: [LanguageEntry]

    /// The switcher earns its place only when there is a choice to make; with
    /// one language the sidebar stays exactly as it was (spec §6).
    public var showsSwitcher: Bool { languages.count > 1 }

    /// The language to open on: the remembered one if it is still usable,
    /// otherwise the first in the registry.
    public func initial(remembered: String?) -> LanguageEntry {
        languages.first { $0.id == remembered } ?? languages[0]
    }

    public func entry(id: String) -> LanguageEntry? {
        languages.first { $0.id == id }
    }

    /// Reads a registry file.
    ///
    /// - Parameters:
    ///   - profiles: the compiled profiles by id. Tests pass fixture profiles.
    ///   - log: receives one line per skipped id.
    /// - Throws: when the file cannot be read or decoded, or when no entry has
    ///   a compiled profile.
    public static func load(
        from url: URL,
        profiles: [String: LanguageProfile] = LanguageProfiles.compiled,
        log: (String) -> Void = LanguageRegistry.log
    ) throws -> LanguageRegistry {
        let file = try JSONDecoder().decode(RegistryFile.self, from: Data(contentsOf: url))
        var usable: [LanguageEntry] = []
        for raw in file.languages {
            guard let profile = profiles[raw.id] else {
                log("language registry: skipping '\(raw.id)': no compiled LanguageProfile")
                continue
            }
            usable.append(LanguageEntry(
                id: raw.id, title: raw.title, icon: raw.icon,
                subjects: raw.subjects, profile: profile
            ))
        }
        guard !usable.isEmpty else { throw RegistryError.noUsableLanguage(url) }
        return LanguageRegistry(languages: usable)
    }

    /// The app's registry: the repo file, or Python alone if it cannot be read.
    ///
    /// The fallback keeps the app working exactly as before the registry
    /// existed, rather than refusing to open over a missing data file.
    public static func loadDefault() -> LanguageRegistry {
        do {
            return try load(from: defaultURL)
        } catch {
            log("language registry: \(error); falling back to Python only")
            return LanguageRegistry(languages: [python])
        }
    }

    /// `curriculum/languages.json` at the repo root, resolved from this source
    /// file the way `DataSink` finds `pyladder-points.jsonl`.
    public static var defaultURL: URL {
        // …/app/Sources/PyLadderLanguages/LanguageRegistry.swift → repo root.
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()  // PyLadderLanguages
            .deletingLastPathComponent()  // Sources
            .deletingLastPathComponent()  // app
            .deletingLastPathComponent()  // repo root
            .appendingPathComponent("curriculum/languages.json")
    }

    /// Python as it was before the registry: every subject offered.
    static let python = LanguageEntry(
        id: "python", title: "Python", icon: "chevron.left.forwardslash.chevron.right",
        subjects: ["code", "typing", "apply", "exercises"], profile: LanguageProfiles.python
    )

    public static func log(_ line: String) {
        Logger(subsystem: "com.eduardoaugustoes.pyladder", category: "languages")
            .warning("\(line, privacy: .public)")
    }

    public enum RegistryError: Error, CustomStringConvertible {
        case noUsableLanguage(URL)

        public var description: String {
            switch self {
            case .noUsableLanguage(let url): "no entry in \(url.path) has a compiled profile"
            }
        }
    }

    private struct RegistryFile: Decodable {
        struct Language: Decodable {
            let id: String
            let title: String
            let icon: String
            let subjects: [String]
        }
        let languages: [Language]
    }
}

/// The language the app reopens on, kept in the app's own defaults domain.
public struct LastLanguage: Sendable {
    private static let key = "com.pyladder.lastLanguage"
    private let suite: String

    /// - Parameter suite: the app passes `RecentProjects.defaultSuite`; tests
    ///   pass their own so they never touch the real store.
    public init(suite: String) {
        self.suite = suite
    }

    private var defaults: UserDefaults {
        UserDefaults(suiteName: suite) ?? .standard
    }

    public var id: String? { defaults.string(forKey: Self.key) }

    public func remember(_ id: String) {
        defaults.set(id, forKey: Self.key)
    }
}
