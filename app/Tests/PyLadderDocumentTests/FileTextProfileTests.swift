import Foundation
import Testing
@testable import PyLadderDocument

/// N2 — byte round-trip.
///
/// Open a file, save it back unchanged, and the bytes must be **identical**. This
/// is the gate that stops PyLadder producing a diff touching every line of
/// someone's repository: Swift's `String` silently normalizes away line endings
/// and BOMs, so without an explicit profile, "open and save" is a destructive
/// edit disguised as a no-op.
///
/// Table-driven over a corpus, because the failures live in the combinations
/// (CRLF *and* no trailing newline, BOM *and* non-ASCII) rather than in any
/// single feature.
@Suite("FileTextProfile — a file survives open→save byte-for-byte (N2)")
struct FileTextProfileRoundTripTests {

    /// One corpus entry: a name for the failure message, and the exact bytes.
    struct Corpus {
        let name: String
        let bytes: [UInt8]

        static let all: [Corpus] = [
            Corpus(name: "empty file", bytes: []),
            Corpus(name: "LF, trailing newline", bytes: Array("a = 1\nb = 2\n".utf8)),
            Corpus(name: "LF, NO trailing newline", bytes: Array("a = 1\nb = 2".utf8)),
            Corpus(name: "CRLF, trailing newline", bytes: Array("a = 1\r\nb = 2\r\n".utf8)),
            Corpus(name: "CRLF, NO trailing newline", bytes: Array("a = 1\r\nb = 2".utf8)),
            Corpus(name: "lone CR (classic Mac)", bytes: Array("a = 1\rb = 2\r".utf8)),
            Corpus(name: "single line, no newline", bytes: Array("print('hi')".utf8)),
            Corpus(name: "blank lines only", bytes: Array("\n\n\n".utf8)),
            Corpus(
                name: "UTF-8 BOM + LF",
                bytes: [0xEF, 0xBB, 0xBF] + Array("a = 1\n".utf8)
            ),
            Corpus(
                name: "UTF-8 BOM + CRLF",
                bytes: [0xEF, 0xBB, 0xBF] + Array("a = 1\r\n".utf8)
            ),
            Corpus(
                name: "non-ASCII identifiers and strings",
                bytes: Array("café = 'não'\nsão = 1\n".utf8)
            ),
            Corpus(name: "emoji in a string", bytes: Array("x = '👨‍👩‍👧 family'\n".utf8)),
            Corpus(
                name: "mixed LF and CRLF",
                bytes: Array("a = 1\r\nb = 2\nc = 3\r\n".utf8)
            ),
            Corpus(
                name: "tabs and trailing whitespace",
                bytes: Array("def f():\n\treturn 1   \n".utf8)
            ),
            Corpus(
                name: "triple-quoted string spanning lines",
                bytes: Array("s = \"\"\"line1\nline2\n\"\"\"\n".utf8)
            ),
        ]
    }

    @Test("every corpus file round-trips byte-for-byte", arguments: Corpus.all)
    func roundTripsExactly(_ corpus: Corpus) throws {
        let original = Data(corpus.bytes)

        let (text, profile) = try FileTextProfile.decode(original)
        let written = profile.encode(text)

        #expect(
            written == original,
            """
            \(corpus.name): bytes changed across open→save.
            original: \(Array(original))
            written:  \(Array(written))
            """
        )
    }

    @Test("mixed line endings are preserved verbatim, not normalized")
    func mixedEndingsAreNotRewritten() throws {
        let original = Data("a\r\nb\nc\r\n".utf8)
        let (text, profile) = try FileTextProfile.decode(original)

        #expect(profile.hasMixedLineEndings)
        // Normalizing here would rewrite every line of the file — the exact
        // unrequested edit N2 exists to prevent.
        #expect(profile.encode(text) == original)
    }

    @Test("a file that is not valid UTF-8 is refused, never guessed")
    func refusesNonUTF8() {
        // 0xFF is not legal anywhere in UTF-8. Guessing an encoding here and
        // re-encoding on save would corrupt the file.
        let undecodable = Data([0x61, 0x3D, 0xFF, 0xFE, 0x0A])

        #expect(throws: FileTextDecodingError.notValidUTF8) {
            _ = try FileTextProfile.decode(undecodable)
        }
    }

    @Test("line ending style is detected from the dominant terminator")
    func detectsDominantLineEnding() throws {
        let crlf = try FileTextProfile.decode(Data("a\r\nb\r\nc\r\n".utf8)).profile
        #expect(crlf.lineEnding == .crlf)
        #expect(!crlf.hasMixedLineEndings)

        let lf = try FileTextProfile.decode(Data("a\nb\nc\n".utf8)).profile
        #expect(lf.lineEnding == .lf)

        let cr = try FileTextProfile.decode(Data("a\rb\rc\r".utf8)).profile
        #expect(cr.lineEnding == .cr)
    }

    @Test("in-memory text is canonicalized to LF so the editor sees one form")
    func canonicalizesForEditing() throws {
        // The editor and lexer should never have to think about \r\n. The
        // profile restores it on the way out.
        let (text, _) = try FileTextProfile.decode(Data("a\r\nb\r\n".utf8))
        #expect(text == "a\nb\n")
        #expect(!text.contains("\r"))
    }

    @Test("an edit preserves the file's original line-ending convention")
    func editedTextKeepsOriginalConvention() throws {
        // Open a CRLF file, edit it in memory (LF, as the editor works), save.
        // The file must stay CRLF — the user's repo convention wins over ours.
        let (text, profile) = try FileTextProfile.decode(Data("a = 1\r\n".utf8))
        let edited = text + "b = 2\n"

        let written = profile.encode(edited)

        #expect(written == Data("a = 1\r\nb = 2\r\n".utf8))
    }

    @Test("trailing-newline state survives an edit that removes it")
    func restoresTrailingNewlineConvention() throws {
        // File had a trailing newline; the user deleted it while editing.
        // POSIX convention (and git's "\ No newline" marker) says restore it.
        let (_, profile) = try FileTextProfile.decode(Data("a = 1\n".utf8))
        #expect(profile.hasTrailingNewline)
        #expect(profile.encode("a = 1") == Data("a = 1\n".utf8))

        // And the inverse: a file that never had one does not gain one.
        let (_, none) = try FileTextProfile.decode(Data("a = 1".utf8))
        #expect(!none.hasTrailingNewline)
        #expect(none.encode("a = 1\n") == Data("a = 1".utf8))
    }
}
