import AppKit
import Testing
import PyLadderEditor
@testable import PyLadderLanguages

/// The Python profile must configure the editor exactly as the hard-coded
/// Python editor did before profiles existed.
@MainActor
@Suite("LanguageProfile — Python configures the editor as before")
struct LanguageProfileTests {

    private func makeTextView(profile: LanguageProfile) -> CodeTextView {
        let container = NSTextContainer()
        let layoutManager = NSTextLayoutManager()
        let contentStorage = NSTextContentStorage()
        contentStorage.addTextLayoutManager(layoutManager)
        layoutManager.textContainer = container
        return CodeTextView(
            frame: .init(x: 0, y: 0, width: 400, height: 300),
            textContainer: container,
            profile: profile
        )
    }

    @Test("the Python profile highlights with the Python lexer")
    func pythonProfileYieldsPythonTokens() {
        let profile = LanguageProfiles.python
        #expect(profile.id == "python")
        #expect(profile.editor == .python)
        #expect(profile.tokens() is PythonTokenProvider)
    }

    @Test("each call builds a fresh provider, since a provider caches one document")
    func tokensFactoryIsFresh() throws {
        let first = try #require(LanguageProfiles.python.tokens() as? PythonTokenProvider)
        let second = try #require(LanguageProfiles.python.tokens() as? PythonTokenProvider)
        #expect(first !== second)
    }

    @Test("Tab in a Python-profile view inserts four spaces")
    func pythonTabInsertsFourSpaces() {
        let textView = makeTextView(profile: LanguageProfiles.python)
        textView.insertTab(nil)
        #expect(textView.string == "    ")
    }

    @Test("a pasted tab is expanded and announced")
    func pythonRefusesTabCharacters() {
        let textView = makeTextView(profile: LanguageProfiles.python)
        var announced = 0
        textView.onIndentSubstitution = { announced += 1 }
        textView.insertText("\tx = 1", replacementRange: textView.selectedRange())
        #expect(textView.string == "    x = 1")
        #expect(announced == 1)
    }

    @Test("the Python profile folds what the editor folded before")
    func pythonFoldsMatchTheDefaultFinder() {
        let source = "\"\"\"Module.\n\nMore.\n\"\"\"\nx = 1\n# a\n# b\n# c\ny = 2\n"
        let regions = LanguageProfiles.python.folds.regions(in: source)
        #expect(regions.count == 2)
        #expect(regions == FoldableRegionFinder().regions(in: source))
    }

    @Test("EditorLanguage dispatches to its grammar's provider")
    func editorLanguageDispatches() {
        #expect(EditorLanguage.python.makeTokenProvider() is PythonTokenProvider)
        #expect(EditorLanguage.none.makeTokenProvider() is NullTokenProvider)
        #expect(EditorLanguage.php.makeTokenProvider() is PhpTokenProvider)
    }

    @Test("the PHP profile highlights with the PHP lexer")
    func phpProfileYieldsPhpTokens() throws {
        let profile = LanguageProfiles.php
        #expect(profile.id == "php")
        #expect(profile.editor == .php)
        #expect(profile.tokens() is PhpTokenProvider)
        #expect(!(profile.tokens() is PythonTokenProvider))
        let first = try #require(profile.tokens() as? PhpTokenProvider)
        let second = try #require(profile.tokens() as? PhpTokenProvider)
        #expect(first !== second)
    }

    @Test("Tab in a PHP-profile view inserts four spaces, and Shift-Tab removes them")
    func phpTabInsertsFourSpaces() {
        let textView = makeTextView(profile: LanguageProfiles.php)
        textView.insertTab(nil)
        #expect(textView.string == "    ")
        textView.insertText("if ($x) {", replacementRange: textView.selectedRange())
        textView.insertBacktab(nil)
        #expect(textView.string == "if ($x) {")
    }

    @Test("the PHP profile folds PHP comments, not Python docstrings")
    func phpFoldsComments() {
        let source = "<?php\n/*\n * a\n */\n$s = \"\"\"\";\n"
        #expect(LanguageProfiles.php.folds.regions(in: source)
            == [FoldableRegion(startLine: 1, endLine: 3, kind: .commentBlock)])
    }

    @Test("PHP is compiled in, so the registry's php entry is usable")
    func phpIsCompiledIn() {
        #expect(LanguageProfiles.compiled["php"]?.editor == .php)
        #expect(LanguageProfiles.compiled["python"]?.editor == .python)
    }

    @Test("a PHP atom that hhvm grades is typed in Hack; every other atom keeps its profile")
    func hackAtomsGetTheHackProfile() {
        let php = LanguageProfiles.php
        #expect(php.editing(graderType: "hhvm-run").editor == .hack)
        #expect(php.editing(graderType: "hh-typecheck").editor == .hack)
        #expect(php.editing(graderType: "hhvm-run").tokens() is HackTokenProvider)
        #expect(php.editing(graderType: "run").editor == .php)
        #expect(LanguageProfiles.python.editing(graderType: "hhvm-run").editor == .python)
        #expect(LanguageProfiles.compiled["hack"] == nil)
    }
}
