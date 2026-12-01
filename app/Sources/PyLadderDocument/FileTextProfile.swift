import Foundation

/// How a file's bytes were encoded, so saving reproduces them exactly.
///
/// Opening a file and saving it back with no edits must produce a
/// **byte-identical** file (invariant N2). That is not automatic: Swift's
/// `String` throws away the details that make bytes what they were. Reading
/// "a\r\nb" and writing the string back yields "a\nb" — a one-character edit
/// that shows up as a diff on every line of someone's repository.
///
/// So the details are captured at load and re-applied at save. The profile is
/// the *memory* of the original bytes; ``FileTextProfile/decode(_:)`` and
/// ``encode(_:)`` are inverses over any file we agree to open.
public struct FileTextProfile: Sendable, Equatable {
    /// Line terminator the file used.
    public enum LineEnding: String, Sendable, Equatable {
        case lf = "\n"
        case crlf = "\r\n"
        /// Classic Mac OS. Vanishingly rare, but round-tripping it costs nothing.
        case cr = "\r"
    }

    /// The dominant line ending, re-applied on save.
    public let lineEnding: LineEnding
    /// A file whose line endings are NOT all the same. Preserved verbatim rather
    /// than normalized, because rewriting them would be an unrequested edit to
    /// every line — exactly what N2 forbids.
    public let hasMixedLineEndings: Bool
    /// Whether the file ended with a newline. POSIX tools care; git shows a
    /// "\ No newline at end of file" marker when it changes.
    public let hasTrailingNewline: Bool
    /// A leading UTF-8 byte-order mark. Rare in Python but legal, and dropping
    /// it silently changes the file.
    public let hasByteOrderMark: Bool

    public init(
        lineEnding: LineEnding,
        hasMixedLineEndings: Bool,
        hasTrailingNewline: Bool,
        hasByteOrderMark: Bool
    ) {
        self.lineEnding = lineEnding
        self.hasMixedLineEndings = hasMixedLineEndings
        self.hasTrailingNewline = hasTrailingNewline
        self.hasByteOrderMark = hasByteOrderMark
    }

    /// The profile for a brand-new file: platform-native, newline-terminated.
    public static let newFile = FileTextProfile(
        lineEnding: .lf,
        hasMixedLineEndings: false,
        hasTrailingNewline: true,
        hasByteOrderMark: false
    )
}

// MARK: - Decoding

/// Why a file could not be opened as text.
///
/// Refusing is deliberate. Guessing an encoding and re-encoding on save would
/// corrupt the file — the one outcome the document layer exists to prevent.
public enum FileTextDecodingError: Error, Equatable {
    /// The bytes are not valid UTF-8. We do not guess a fallback encoding.
    case notValidUTF8
}

private let utf8ByteOrderMark: [UInt8] = [0xEF, 0xBB, 0xBF]

extension FileTextProfile {
    /// Read bytes as text, remembering everything needed to write them back.
    ///
    /// Line endings are normalized to `\n` **in memory only** — the editor and
    /// the lexer get one canonical form, and ``encode(_:)`` restores the
    /// original on the way out. A mixed-ending file is the exception: it is left
    /// exactly as-is, since there is no single "original" to restore.
    public static func decode(_ data: Data) throws -> (text: String, profile: FileTextProfile) {
        var bytes = [UInt8](data)

        let hasByteOrderMark = bytes.starts(with: utf8ByteOrderMark)
        if hasByteOrderMark { bytes.removeFirst(utf8ByteOrderMark.count) }

        guard let raw = String(bytes: bytes, encoding: .utf8) else {
            throw FileTextDecodingError.notValidUTF8
        }

        let crlfCount = raw.ranges(of: "\r\n").count
        // A \r that isn't part of \r\n is a lone-CR terminator.
        let crCount = raw.reduce(into: 0) { count, character in
            if character == "\r" { count += 1 }
        } - crlfCount
        // Swift treats "\r\n" as ONE Character, so counting "\n" over Characters
        // would miss them; count over unicodeScalars and subtract the CRLF pairs.
        let lfCount = raw.unicodeScalars.reduce(into: 0) { count, scalar in
            if scalar == "\n" { count += 1 }
        } - crlfCount

        let present = [(crlfCount, LineEnding.crlf), (lfCount, .lf), (crCount, .cr)]
            .filter { $0.0 > 0 }
        let dominant = present.max { $0.0 < $1.0 }?.1 ?? .lf
        let hasMixedLineEndings = present.count > 1

        let hasTrailingNewline = raw.hasSuffix("\n") || raw.hasSuffix("\r")

        // Canonicalize for in-memory use — but only when there is one true
        // original to restore. CRLF first: it contains LF.
        let text = hasMixedLineEndings
            ? raw
            : raw.replacingOccurrences(of: "\r\n", with: "\n")
                 .replacingOccurrences(of: "\r", with: "\n")

        return (text, FileTextProfile(
            lineEnding: dominant,
            hasMixedLineEndings: hasMixedLineEndings,
            hasTrailingNewline: hasTrailingNewline,
            hasByteOrderMark: hasByteOrderMark
        ))
    }

    /// Write text back out in the shape the file originally had.
    ///
    /// Inverse of ``decode(_:)``: `encode(decode(bytes)) == bytes` for every
    /// file we agree to open. That equality is invariant N2, and it is tested
    /// against a corpus rather than assumed.
    public func encode(_ text: String) -> Data {
        var out = text

        // A mixed-ending file was never canonicalized, so it must not be
        // re-expanded — its terminators are already literal.
        if !hasMixedLineEndings && lineEnding != .lf {
            out = out.replacingOccurrences(of: "\n", with: lineEnding.rawValue)
        }

        // Match the original's trailing-newline state. Text edited in the
        // editor may have gained or lost one; the file's convention wins.
        let terminator = hasMixedLineEndings ? "\n" : lineEnding.rawValue
        let endsWithNewline = out.hasSuffix("\n") || out.hasSuffix("\r")
        if hasTrailingNewline && !endsWithNewline && !out.isEmpty {
            out += terminator
        } else if !hasTrailingNewline && endsWithNewline {
            while out.hasSuffix("\n") || out.hasSuffix("\r") { out.removeLast() }
        }

        var data = Data()
        if hasByteOrderMark { data.append(contentsOf: utf8ByteOrderMark) }
        data.append(contentsOf: Array(out.utf8))
        return data
    }
}
