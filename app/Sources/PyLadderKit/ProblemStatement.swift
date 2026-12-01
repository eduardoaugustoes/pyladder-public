import Foundation

/// One block of an APPLY problem statement: prose to read, or code to copy.
public enum ProblemBlock: Equatable, Sendable {
    case prose(String)
    case code(String)
}

/// A run of prose that is either plain text or `inline code`.
public struct InlineSpan: Equatable, Sendable {
    public let text: String
    public let isCode: Bool

    public init(_ text: String, isCode: Bool) {
        self.text = text
        self.isCode = isCode
    }
}

/// Splits a problem statement into prose and code, so the prompt card can set
/// prose in a reading font and code in a monospaced panel.
///
/// Problems are authored as plain strings, and the shipped ones mark code
/// informally: an indented block under a lead-in line ("The stack object:"),
/// a bare `class Inventory:` with indented methods, or a one-line
/// `def f(s): ...`. Those shapes are recognised as they are, so no existing
/// problem has to be rewritten; a ``` fence is the explicit form for new ones.
public enum ProblemStatement {
    public static func blocks(_ text: String) -> [ProblemBlock] {
        var blocks: [ProblemBlock] = []
        var chunk: [String] = []
        var fenced: [String]?

        func flushChunk() {
            blocks += classify(chunk)
            chunk = []
        }

        for line in text.components(separatedBy: "\n") {
            let isFence = line.trimmingCharacters(in: .whitespaces).hasPrefix("```")
            if var open = fenced {
                if isFence {
                    blocks.append(.code(dedent(open).joined(separator: "\n")))
                    fenced = nil
                } else {
                    open.append(line)
                    fenced = open
                }
            } else if isFence {
                flushChunk()
                fenced = []
            } else if line.trimmingCharacters(in: .whitespaces).isEmpty {
                flushChunk()
            } else {
                chunk.append(line)
            }
        }
        // An unclosed fence still reads as code rather than vanishing.
        if let open = fenced, !open.isEmpty {
            blocks.append(.code(dedent(open).joined(separator: "\n")))
        }
        flushChunk()
        return blocks
    }

    /// Backtick-delimited spans only. Full Markdown is deliberately not parsed:
    /// prompts contain `*_AT` and `2*i+1`, which emphasis rules would eat.
    public static func inlineSpans(_ prose: String) -> [InlineSpan] {
        prose.components(separatedBy: "`").enumerated().compactMap { index, part in
            part.isEmpty ? nil : InlineSpan(part, isCode: index % 2 == 1)
        }
    }

    // MARK: - Informal shapes

    private static func classify(_ lines: [String]) -> [ProblemBlock] {
        guard let first = lines.first else { return [] }
        if isIndented(first) || opensCode(first) {
            return [.code(dedent(lines).joined(separator: "\n"))]
        }
        guard let start = lines.firstIndex(where: isIndented) else {
            return [.prose(lines.joined(separator: " "))]
        }
        return [
            .prose(lines[..<start].joined(separator: " ")),
            .code(dedent(Array(lines[start...])).joined(separator: "\n")),
        ]
    }

    private static func isIndented(_ line: String) -> Bool {
        line.hasPrefix("    ") || line.hasPrefix("\t")
    }

    private static func opensCode(_ line: String) -> Bool {
        ["def ", "class ", "async def ", "@"].contains { line.hasPrefix($0) }
    }

    private static func dedent(_ lines: [String]) -> [String] {
        let margin = lines
            .filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
            .map { $0.prefix { $0 == " " }.count }
            .min() ?? 0
        return lines.map { String($0.dropFirst(min(margin, $0.prefix { $0 == " " }.count))) }
    }
}
