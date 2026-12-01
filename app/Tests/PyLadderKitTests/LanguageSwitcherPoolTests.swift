import Foundation
import Testing
@testable import PyLadderKit

/// One lazy client per language, each launched with `--language <id>`.
@MainActor
@Suite("LanguageSwitcher — the sidecar pool")
struct LanguageSwitcherPoolTests {

    @Test("the default launcher runs pyladderd --language <id> from sidecar/")
    func launchesTheLanguage() {
        let pool = SidecarPool()
        let launcher = pool.launcher(for: "beta")
        #expect(launcher.arguments == ["run", "pyladderd", "--language", "beta"])
        #expect(launcher.currentDirectory == SidecarLauncher.defaultSidecarDirectory)
        #expect(pool.launcher(for: "python").arguments == ["run", "pyladderd", "--language", "python"])
    }

    @Test("a client is built on first use per language, then reused")
    func clientsAreLazyAndCached() {
        var built: [String] = []
        let pool = SidecarPool { language in
            built.append(language)
            return SidecarLauncher.pyladderd(language: language)
        }
        #expect(built.isEmpty)
        let python = pool.client(for: "python")
        #expect(pool.client(for: "python") === python)
        #expect(pool.client(for: "beta") !== python)
        #expect(built == ["python", "beta"])
    }

    @Test("without a language the launch is today's")
    func legacyLaunchUnchanged() {
        #expect(SidecarLauncher.pyladderd().arguments == ["run", "pyladderd"])
    }
}
