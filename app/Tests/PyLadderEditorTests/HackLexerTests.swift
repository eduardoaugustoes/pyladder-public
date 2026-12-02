import Foundation
import Testing
@testable import PyLadderEditor

/// Hack is taught inside the PHP language (sidecar engine item E7), so its
/// atoms are typed with PHP's lexer in its Hack dialect: `<?hh` is a tag and
/// Hack's own words get colors, while PHP code keeps PHP's words only.
@Suite("HackLexer — PHP's lexer with Hack's tag and words")
struct HackLexerTests {

    private func scopes(_ line: String, dialect: PhpLexer.Dialect) -> [(String, String)] {
        let characters = Array(line)
        let (tokens, _) = PhpLexer(dialect: dialect).tokenize(line: line, startingFrom: .start)
        return tokens.map { (String(characters[$0.range]), $0.scope.rawValue) }
    }

    @Test("<?hh is a tag in Hack, and not in PHP")
    func colorsTheHackOpenTag() {
        #expect(scopes("<?hh", dialect: .hack).map { "\($0.0) \($0.1)" } == ["<?hh tag"])
        #expect(!scopes("<?hh", dialect: .php).contains { $0 == ("<?hh", "tag") })
    }

    @Test("Hack's keywords and types color only in Hack")
    func colorsHackWords() {
        let line = "function f(inout vec<int> $xs): Awaitable<dict<string, num>> {"
        let hack = scopes(line, dialect: .hack)
        #expect(hack.contains { $0 == ("inout", "keyword") })
        #expect(hack.contains { $0 == ("vec", "builtin") })
        #expect(hack.contains { $0 == ("Awaitable", "builtin") })
        #expect(hack.contains { $0 == ("dict", "builtin") })
        #expect(hack.contains { $0 == ("num", "builtin") })
        let php = scopes(line, dialect: .php)
        #expect(!php.contains { $0.0 == "inout" || $0.0 == "vec" })
    }

    @Test("HackLexer is the Hack dialect, and the PHP default is unchanged")
    func hackLexerIsTheHackDialect() {
        let line = "$s = shape('id' => 1);"
        let (viaType, _) = HackLexer().tokenize(line: line, startingFrom: HackLexer.initialState)
        let (viaDialect, _) = PhpLexer(dialect: .hack).tokenize(line: line, startingFrom: .start)
        #expect(viaType == viaDialect)
        #expect(PhpLexer().dialect == .php)
        #expect(EditorLanguage.hack.makeTokenProvider() is HackTokenProvider)
    }
}
