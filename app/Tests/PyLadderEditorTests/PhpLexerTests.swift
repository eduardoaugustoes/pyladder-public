import Foundation
import Testing
@testable import PyLadderEditor

@Suite("PhpLexer — colors PHP the way PHP reads it")
struct PhpLexerTests {

    private func scopes(_ line: String, from state: PhpLexer.LineState = .start) -> [(String, String)] {
        let characters = Array(line)
        let (tokens, _) = PhpLexer().tokenize(line: line, startingFrom: state)
        return tokens.map { (String(characters[$0.range]), $0.scope.rawValue) }
    }

    private func documentScopes(_ text: String) -> [[(String, String)]] {
        let lines = text.components(separatedBy: "\n")
        let (tokens, _) = PhpLexer().tokenizeDocument(text)
        return zip(lines, tokens).map { line, lineTokens in
            let characters = Array(line)
            return lineTokens.map { (String(characters[$0.range]), $0.scope.rawValue) }
        }
    }

    @Test("open and close tags are tags, and ?> switches to inline text")
    func colorsTags() {
        #expect(scopes("<?php echo 1; ?>").contains { $0 == ("<?php", "tag") })
        #expect(scopes("<?php echo 1; ?>").contains { $0 == ("?>", "tag") })
        let (_, after) = PhpLexer().tokenize(line: "<?php echo 1; ?> <b>if</b>", startingFrom: .start)
        #expect(after.inHtml)
        #expect(!scopes("<?php echo 1; ?> <b>if</b>").contains { $0.0 == "if" },
                "text after ?> is not code")
        #expect(scopes("<p><?= $name ?></p>", from: PhpLexer.LineState(inHtml: true))
            .contains { $0 == ("<?=", "tag") })
    }

    @Test("a $variable is its own scope, sigil included")
    func colorsVariables() {
        let result = scopes("$total = $price * $qty;")
        #expect(result.filter { $0.1 == "variable" }.map(\.0) == ["$total", "$price", "$qty"])
        #expect(scopes("$this->name").contains { $0 == ("$this", "variable") })
        #expect(scopes("$$dynamic").contains { $0 == ("$$dynamic", "variable") })
    }

    @Test("keywords are colored, case-insensitively")
    func colorsKeywords() {
        let result = scopes("foreach ($items as $item) { return NULL; }")
        #expect(result.contains { $0 == ("foreach", "keyword") })
        #expect(result.contains { $0 == ("as", "keyword") })
        #expect(result.contains { $0 == ("return", "keyword") })
        #expect(result.contains { $0 == ("NULL", "keyword") })
        #expect(scopes("$f = fn($x) => match($x) { default => 0 };")
            .contains { $0 == ("match", "keyword") })
        #expect(scopes("readonly class Point {}").contains { $0 == ("readonly", "keyword") })
    }

    @Test("builtins are distinguished, but not as member names")
    func colorsBuiltins() {
        let result = scopes("echo strlen($s) + count($list);")
        #expect(result.contains { $0 == ("strlen", "builtin") })
        #expect(result.contains { $0 == ("count", "builtin") })
        #expect(scopes("function f(int $x): string {}").contains { $0 == ("int", "builtin") })
        #expect(!scopes("$list->count").contains { $0.0 == "count" },
                "a property named count is not the builtin")
        #expect(!scopes("Foo::count()").contains { $0.0 == "count" })
    }

    @Test("the name being defined is highlighted")
    func colorsDefinitionNames() {
        #expect(scopes("function calculateTotal(array $items): int")
            .contains { $0 == ("calculateTotal", "definitionName") })
        #expect(scopes("final class OrderRepository")
            .contains { $0 == ("OrderRepository", "definitionName") })
        #expect(scopes("function &ref()").contains { $0 == ("ref", "definitionName") })
        #expect(!scopes("$x = calculateTotal(1);").contains { $0.1 == "definitionName" })
    }

    @Test("numbers of every common form are colored")
    func colorsNumbers() {
        for source in ["$x = 42;", "$x = 3.14;", "$x = 0xFF;", "$x = 0b101;", "$x = 0o17;",
                       "$x = 1_000_000;", "$x = 1e10;", "$x = .5;"] {
            #expect(scopes(source).contains { $0.1 == "number" }, "no number in: \(source)")
        }
        #expect(scopes("$x2 = 1;").filter { $0.1 == "number" }.map(\.0) == ["1"],
                "a digit inside a variable name is not a number")
    }

    @Test("single, double and backtick strings are opaque")
    func colorsStrings() {
        #expect(scopes("$a = 'it\\'s';").contains { $0 == ("'it\\'s'", "string") })
        let double = scopes(#"$b = "Hi {$user->name} // not a comment";"#)
        #expect(double.contains { $0 == (#""Hi {$user->name} // not a comment""#, "string") })
        #expect(!double.contains { $0.1 == "comment" || $0.1 == "variable" && $0.0 == "$user" })
        #expect(scopes("$c = `ls -la`;").contains { $0 == ("`ls -la`", "string") })
    }

    @Test("a quoted string runs across lines, as PHP allows")
    func quotedStringSpansLines() {
        let lines = documentScopes("$s = 'one\ntwo # still string\nthree';\n$t = 1;")
        #expect(lines[1].map { "\($0.0)|\($0.1)" } == ["two # still string|string"])
        #expect(lines[2].first! == ("three'", "string"))
        #expect(lines[3].contains { $0 == ("$t", "variable") })
    }

    @Test("a heredoc spans lines as one string, and its label carries in the state")
    func heredocSpansLines() {
        let source = """
            $html = <<<HTML
              <p>$name // not a comment</p>
              HTML . 'x';
            $after = 1;
            """
        let (tokens, states) = PhpLexer().tokenizeDocument(source)
        #expect(states[0].heredocLabel == "HTML")
        #expect(states[1].heredocLabel == "HTML")
        #expect(states[2].heredocLabel == nil)
        #expect(states[3] == .start)

        let lines = documentScopes(source)
        #expect(lines[0].contains { $0 == ("$html", "variable") })
        #expect(lines[0].contains { $0 == ("<<<HTML", "string") })
        #expect(lines[1].map { "\($0.0)|\($0.1)" } == ["  <p>$name // not a comment</p>|string"])
        #expect(lines[2].first! == ("  HTML", "string"))
        #expect(lines[2].contains { $0 == (".", "operator") },
                "code after the closing label is lexed again")
        #expect(lines[3].contains { $0 == ("$after", "variable") })
        #expect(tokens.count == 4)
    }

    @Test("a nowdoc and a quoted heredoc label work the same way")
    func nowdocSpansLines() {
        for opener in ["<<<'EOT'", "<<<\"EOT\"", "<<< EOT"] {
            let (_, states) = PhpLexer().tokenizeDocument("$x = \(opener)\nbody\nEOT;\n")
            #expect(states[0].heredocLabel == "EOT", "\(opener) did not open")
            #expect(states[2] == .start, "\(opener) did not close")
        }
    }

    @Test("a label inside the body does not close the heredoc unless it stands alone")
    func heredocLabelMustStandAlone() {
        let (_, states) = PhpLexer().tokenizeDocument("$x = <<<EOT\nEOTX\nEOT\n")
        #expect(states[1].heredocLabel == "EOT", "EOTX is body text")
        #expect(states[2].heredocLabel == nil)
    }

    @Test("//, # and /* */ are comments")
    func colorsComments() {
        #expect(scopes("$x = 1; // set x").contains { $0 == ("// set x", "comment") })
        #expect(scopes("$x = 1; # set x").contains { $0 == ("# set x", "comment") })
        #expect(scopes("$x = /* inline */ 1;").contains { $0 == ("/* inline */", "comment") })
        #expect(scopes("$x = /* inline */ 1;").contains { $0 == ("1", "number") })
    }

    @Test("a line comment ends at ?>")
    func lineCommentEndsAtCloseTag() {
        let result = scopes("// note ?> text")
        #expect(result.contains { $0 == ("// note ", "comment") })
        #expect(result.contains { $0 == ("?>", "tag") })
    }

    @Test("a /* */ comment spans lines and carries in the state")
    func blockCommentSpansLines() {
        let lines = documentScopes("/**\n * $notAVariable\n */\n$x = 1;")
        #expect(lines[1].map { "\($0.0)|\($0.1)" } == [" * $notAVariable|comment"])
        #expect(lines[2].map { "\($0.0)|\($0.1)" } == [" */|comment"])
        #expect(lines[3].contains { $0 == ("$x", "variable") })
        let (_, states) = PhpLexer().tokenizeDocument("/**\n * x\n */")
        #expect(states.map(\.inBlockComment) == [true, true, false])
    }

    @Test("#[Attr] is an attribute, not a comment")
    func attributeIsNotAComment() {
        let result = scopes("#[Attribute] final class Route {}")
        #expect(!result.contains { $0.1 == "comment" })
        #expect(result.contains { $0 == ("final", "keyword") })
    }

    @Test("-> and => are operators, and the long forms are read whole")
    func colorsOperators() {
        let arrow = scopes("$user->name")
        #expect(arrow.contains { $0 == ("->", "operator") })
        #expect(scopes("['a' => 1]").contains { $0 == ("=>", "operator") })
        for op in ["?->", "::", "===", "!==", "<=>", "??", "??=", "..."] {
            let result = scopes("$a \(op) $b")
            #expect(result.contains { $0 == (op, "operator") }, "\(op) was split: \(result)")
        }
        #expect(scopes("$r = [...$a];").contains { $0 == ("...", "operator") })
    }

    @Test("token ranges always lie within their line")
    func tokenRangesAreValid() {
        let source = Self.corpus
        let lines = source.components(separatedBy: "\n")
        let (tokensByLine, _) = PhpLexer().tokenizeDocument(source)
        for (index, tokens) in tokensByLine.enumerated() {
            for token in tokens {
                #expect(token.range.lowerBound >= 0)
                #expect(token.range.upperBound <= Array(lines[index]).count)
            }
        }
    }

    static let corpus = """
        <?php
        declare(strict_types=1);

        /**
         * A repository.
         */
        #[Entity]
        final class Repository
        {
            public function __construct(private array $rows = []) {}

            public function find(string $key): ?array
            {
                // look it up
                $sql = "SELECT * FROM t WHERE k = '$key'";
                $tpl = <<<SQL
                    SELECT 1
                    SQL;
                return $this->rows[$key] ?? null; # missing
            }
        }
        ?>
        <p>done</p>
        """

    /// Re-lex from `changedLine` until the carried state converges, as the
    /// provider does, and compare with a full pass.
    @Test("re-lexing from any single line reproduces the full-document states")
    func incrementalMatchesFull() {
        let lexer = PhpLexer()
        let (_, fullStates) = lexer.tokenizeDocument(Self.corpus)
        let lines = Self.corpus.components(separatedBy: "\n")
        for changedLine in lines.indices {
            var states = fullStates
            var state = changedLine > 0 ? fullStates[changedLine - 1] : .start
            for index in changedLine..<lines.count {
                let (_, next) = lexer.tokenize(line: lines[index], startingFrom: state)
                let converged = next == fullStates[index] && index > changedLine
                states[index] = next
                state = next
                if converged { break }
            }
            #expect(states == fullStates, "re-lexing from line \(changedLine) diverged")
        }
    }
}

@Suite("PhpTokenProvider — incremental results equal a fresh lex")
struct PhpTokenProviderTests {

    private func normalized(_ tokens: [(NSRange, ScopeName)]) -> [String] {
        tokens.map { "\($0.0.location):\($0.0.length):\($0.1.rawValue)" }.sorted()
    }

    private func full(_ text: String) -> NSRange { NSRange(location: 0, length: text.utf16.count) }

    @Test("after an edit, a warm provider matches a fresh one exactly")
    func incrementalMatchesFresh() {
        let source = PhpLexerTests.corpus
        let edits: [(name: String, text: String)] = [
            ("edit a line", source.replacingOccurrences(of: "// look it up", with: "$n = 42;")),
            ("open a heredoc", source.replacingOccurrences(of: "declare(strict_types=1);", with: "$x = <<<EOT")),
            ("open a block comment", source.replacingOccurrences(of: "#[Entity]", with: "/* open")),
            ("open a string", source.replacingOccurrences(of: "// look it up", with: "$s = 'open")),
            ("close the tag early", source.replacingOccurrences(of: "<?php", with: "<?php ?>")),
        ]
        for edit in edits {
            let warm = PhpTokenProvider()
            _ = warm.tokens(in: source, range: full(source))
            let offset = zip(source, edit.text).prefix { $0 == $1 }.count
            warm.invalidate(from: offset, in: edit.text)
            let cold = PhpTokenProvider()
            #expect(normalized(warm.tokens(in: edit.text, range: full(edit.text)))
                    == normalized(cold.tokens(in: edit.text, range: full(edit.text))),
                    "\(edit.name): the warm provider diverged")
        }
    }

    @Test("typing on one line re-lexes only that line")
    func editStopsEarly() {
        let source = Array(repeating: "$x = strlen('a') -> y; // c", count: 500).joined(separator: "\n")
        let provider = PhpTokenProvider()
        _ = provider.tokens(in: source, range: full(source))
        let edited = source.replacingOccurrences(of: "$x", with: "$yy", options: [], range: source.startIndex..<source.index(source.startIndex, offsetBy: 2))
        provider.invalidate(from: 0, in: edited)
        _ = provider.tokens(in: edited, range: full(edited))
        #expect(provider.linesLexedInLastRefresh < 5)
    }
}

@Suite("PHP folds — comment runs and /* */ blocks")
struct PhpFoldTests {

    @Test("a /* */ block and a // or # run fold; a short run does not")
    func foldsComments() {
        let source = """
            <?php
            /**
             * Doc.
             */
            // one
            # two
            // three
            $x = 1;
            // a
            // b
            """
        let regions = FoldableRegionFinder.php.regions(in: source)
        #expect(regions.contains(FoldableRegion(startLine: 1, endLine: 3, kind: .commentBlock)))
        #expect(regions.contains(FoldableRegion(startLine: 4, endLine: 6, kind: .commentBlock)))
        #expect(regions.count == 2)
    }

    @Test("// lines inside a block comment or heredoc are not a run, nor are attributes")
    func ignoresCommentLookalikes() {
        let inHeredoc = "$x = <<<EOT\n// a\n// b\n// c\nEOT;\n"
        #expect(FoldableRegionFinder.php.regions(in: inHeredoc).isEmpty)
        let attributes = "#[A]\n#[B]\n#[C]\nfunction f() {}"
        #expect(FoldableRegionFinder.php.regions(in: attributes).isEmpty)
    }

    @Test("the Python finder is unchanged by PHP's")
    func pythonStillFoldsHashRuns() {
        let source = "# a\n# b\n# c\nx = 1"
        #expect(FoldableRegionFinder().regions(in: source).count == 1)
        #expect(FoldableRegionFinder.php.regions(in: source).count == 1)
    }
}
