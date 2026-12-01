import Foundation
import Testing
import PyLadderEditor
@testable import PyLadderLanguages

/// The registry decides whether the sidebar shows a switcher and which
/// sections each language shows (spec §5.1 and §6).
@Suite("LanguageSwitcher — the registry drives the switcher and the sections")
struct LanguageSwitcherTests {

    private static let pythonJSON = """
        {"id": "python", "title": "Python", "icon": "chevron.left.forwardslash.chevron.right",
         "curriculum_root": ".", "database": "../sidecar/pyladder-exercises.sqlite3",
         "plugin": "python", "subjects": ["code", "typing", "apply", "exercises"]}
        """
    private static let betaJSON = """
        {"id": "beta", "title": "Beta", "icon": "b.circle", "curriculum_root": "languages/beta",
         "database": "beta.sqlite3", "plugin": "beta", "subjects": ["code", "typing"]}
        """
    private static let unknownJSON = """
        {"id": "gamma", "title": "Gamma", "icon": "g.circle", "curriculum_root": "languages/gamma",
         "database": "gamma.sqlite3", "plugin": "gamma", "subjects": ["code"]}
        """

    private static let beta = LanguageProfile(
        id: "beta", editor: .none, tokens: { NullTokenProvider() },
        indentation: .fourSpaces, folds: FoldableRegionFinder()
    )
    private static let profiles = ["python": LanguageProfiles.python, "beta": beta]

    private func registry(_ entries: [String], log: (String) -> Void = { _ in }) throws -> LanguageRegistry {
        let folder = FileManager.default.temporaryDirectory
            .appendingPathComponent("language-switcher-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let url = folder.appendingPathComponent("languages.json")
        try Data("{\"languages\": [\(entries.joined(separator: ","))]}".utf8).write(to: url)
        return try LanguageRegistry.load(from: url, profiles: Self.profiles, log: log)
    }

    @Test("one usable language hides the switcher")
    func oneEntryHidesTheSwitcher() throws {
        let registry = try registry([Self.pythonJSON])
        #expect(registry.languages.map(\.id) == ["python"])
        #expect(!registry.showsSwitcher)
    }

    @Test("two usable languages show the switcher, in registry order")
    func twoEntriesShowTheSwitcher() throws {
        let registry = try registry([Self.pythonJSON, Self.betaJSON])
        #expect(registry.languages.map(\.id) == ["python", "beta"])
        #expect(registry.showsSwitcher)
        #expect(registry.entry(id: "beta")?.profile.editor == EditorLanguage.none)
    }

    @Test("an id with no compiled profile is skipped, with a log line")
    func unknownIdIsSkipped() throws {
        var lines: [String] = []
        let registry = try registry([Self.pythonJSON, Self.unknownJSON]) { lines.append($0) }
        #expect(registry.languages.map(\.id) == ["python"])
        #expect(!registry.showsSwitcher)
        #expect(lines.count == 1)
        #expect(lines.first?.contains("gamma") == true)
    }

    @Test("sections the language does not offer hide; RECALL, Projects and Settings stay")
    func subjectsHide() throws {
        let beta = try #require(try registry([Self.pythonJSON, Self.betaJSON]).entry(id: "beta"))
        #expect(beta.shows(section: "CODE"))
        #expect(beta.shows(section: "TYPING"))
        #expect(!beta.shows(section: "APPLY"))
        #expect(!beta.shows(section: "EXERCISES"))
        #expect(beta.shows(section: "RECALL"))
        #expect(beta.shows(section: nil))
    }

    @Test("Python shows every section, as before the registry")
    func pythonShowsEverySection() throws {
        let python = try #require(try registry([Self.pythonJSON]).entry(id: "python"))
        for section in ["CODE", "TYPING", "APPLY", "RECALL", "EXERCISES", nil] {
            #expect(python.shows(section: section))
        }
    }

    @Test("the app opens on the remembered language, or the first when it is gone")
    func initialLanguage() throws {
        let registry = try registry([Self.pythonJSON, Self.betaJSON])
        #expect(registry.initial(remembered: "beta").id == "beta")
        #expect(registry.initial(remembered: "gamma").id == "python")
        #expect(registry.initial(remembered: nil).id == "python")
    }

    @Test("the last language survives a new store on the same suite")
    func lastLanguageIsRemembered() {
        let suite = "pyladder-tests-last-language-\(UUID().uuidString)"
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        #expect(LastLanguage(suite: suite).id == nil)
        LastLanguage(suite: suite).remember("beta")
        #expect(LastLanguage(suite: suite).id == "beta")
    }

    @Test("the repo registry yields Python then PHP, so the switcher shows")
    func repoRegistryShowsTheSwitcher() throws {
        var skipped: [String] = []
        let registry = try LanguageRegistry.load(from: LanguageRegistry.defaultURL) { skipped.append($0) }
        #expect(registry.languages.map(\.id) == ["python", "php"])
        #expect(registry.showsSwitcher)
        #expect(skipped.isEmpty)
        #expect(registry.languages[0].subjects == ["code", "typing", "apply", "exercises"])
        #expect(registry.initial(remembered: nil).id == "python")
    }

    @Test("with the repo registry, PHP hides APPLY and EXERCISES and keeps the rest")
    func repoRegistryPhpSubjects() throws {
        let registry = try LanguageRegistry.load(from: LanguageRegistry.defaultURL)
        let php = try #require(registry.entry(id: "php"))
        #expect(php.title == "PHP / Hack")
        #expect(php.profile.editor == .php)
        #expect(!php.shows(section: "APPLY"))
        #expect(!php.shows(section: "EXERCISES"))
        for section in ["CODE", "TYPING", "RECALL", nil] {
            #expect(php.shows(section: section))
        }
        let python = try #require(registry.entry(id: "python"))
        for section in ["CODE", "TYPING", "APPLY", "RECALL", "EXERCISES", nil] {
            #expect(python.shows(section: section))
        }
    }
}
