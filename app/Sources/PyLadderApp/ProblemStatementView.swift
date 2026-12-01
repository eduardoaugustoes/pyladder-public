import PyLadderKit
import SwiftUI

/// An APPLY problem statement, set the way a programming problem is: prose in a
/// reading font, `inline code` as monospaced chips, code blocks in a panel.
///
/// The prompt used to be one 26pt monospaced string, so a signature line wrapped
/// mid-token and read as prose while the prose read as code.
struct ProblemStatementView: View {
    let text: String
    var style: Style = .apply

    /// Type sizes per screen. Practice keeps its prompt large -- it is read
    /// before a timed attempt, from further back -- so it gets its own scale
    /// rather than the APPLY card's.
    struct Style {
        var prose: CGFloat
        var proseWeight: Font.Weight
        var inlineCode: CGFloat
        var code: CGFloat

        static let apply = Style(prose: 18, proseWeight: .regular, inlineCode: 16, code: 13)
        static let practice = Style(prose: 26, proseWeight: .medium, inlineCode: 23, code: 17)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ForEach(Array(ProblemStatement.blocks(text).enumerated()), id: \.offset) { _, block in
                switch block {
                case .prose(let prose):
                    Text(Self.styled(prose, codeSize: style.inlineCode))
                        .font(.system(size: style.prose, weight: style.proseWeight))
                        .foregroundStyle(PyLadderPalette.title)
                        .lineSpacing(6)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                case .code(let code):
                    CodePanel(code: code, size: style.code)
                }
            }
        }
    }

    private static func styled(_ prose: String, codeSize: CGFloat) -> AttributedString {
        var out = AttributedString()
        for span in ProblemStatement.inlineSpans(prose) {
            var run = AttributedString(span.text)
            if span.isCode {
                run.font = .system(size: codeSize, weight: .medium, design: .monospaced)
                run.foregroundColor = PyLadderPalette.accent
                run.backgroundColor = PyLadderPalette.accent.opacity(0.12)
            }
            out += run
        }
        return out
    }
}

/// A code block. Long lines scroll sideways instead of wrapping: a wrapped
/// signature is no longer a signature.
private struct CodePanel: View {
    let code: String
    let size: CGFloat

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Text(PythonHighlight.attributed(code))
                .font(.system(size: size, weight: .regular, design: .monospaced))
                .lineSpacing(4)
                .fixedSize()
                .textSelection(.enabled)
                .padding(.horizontal, 16).padding(.vertical, 14)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10)
                .fill(PyLadderPalette.editorFill)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .strokeBorder(Color.white.opacity(0.07))
        )
    }
}

/// Just enough colour to read Python at a glance: keywords, comments, strings.
/// Not a tokenizer -- a `#` inside a string ends the line early -- which is
/// acceptable for authored problem statements and wrong for learner code.
enum PythonHighlight {
    private static let keywords: Set<String> = [
        "def", "class", "return", "if", "elif", "else", "for", "while", "in", "not",
        "and", "or", "is", "None", "True", "False", "self", "import", "from", "with",
        "as", "lambda", "yield", "raise", "try", "except", "pass",
    ]

    static func attributed(_ code: String) -> AttributedString {
        var out = AttributedString()
        for (index, line) in code.components(separatedBy: "\n").enumerated() {
            if index > 0 { out += AttributedString("\n") }
            let hash = line.firstIndex(of: "#")
            out += tokens(String(line[..<(hash ?? line.endIndex)]))
            if let hash {
                var comment = AttributedString(String(line[hash...]))
                comment.foregroundColor = PyLadderPalette.subtle
                out += comment
            }
        }
        return out
    }

    private static func tokens(_ text: String) -> AttributedString {
        var out = AttributedString()
        var word = ""
        var quote: Character?
        var literal = ""

        func flushWord() {
            guard !word.isEmpty else { return }
            var run = AttributedString(word)
            run.foregroundColor = keywords.contains(word) ? PyLadderPalette.accent : PyLadderPalette.title
            out += run
            word = ""
        }

        for ch in text {
            if let open = quote {
                literal.append(ch)
                if ch == open {
                    var run = AttributedString(literal)
                    run.foregroundColor = PyLadderPalette.pass
                    out += run
                    literal = ""
                    quote = nil
                }
            } else if ch == "'" || ch == "\"" {
                flushWord()
                quote = ch
                literal = String(ch)
            } else if ch.isLetter || ch.isNumber || ch == "_" {
                word.append(ch)
            } else {
                flushWord()
                var run = AttributedString(String(ch))
                run.foregroundColor = PyLadderPalette.title
                out += run
            }
        }
        flushWord()
        if !literal.isEmpty {
            var run = AttributedString(literal)
            run.foregroundColor = PyLadderPalette.pass
            out += run
        }
        return out
    }
}
