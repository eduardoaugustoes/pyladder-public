import Foundation

/// A single recorded keystroke: the character (or a control token) and the
/// monotonic time offset, in seconds, from the first keystroke of the attempt.
///
/// This is the Swift twin of the Python trainer's event record
/// (`trainer/exercise.py`), where each event is `{"t": offset, "k": key}`.
/// The control tokens deliberately match the Python side so recordings are
/// interchangeable: `<bs>` for a backspace, `<nl>` for a newline.
public struct Keystroke: Sendable, Equatable, Codable {
    /// The kind of a keystroke — a literal character or a control token.
    ///
    /// Coded as its Python-compatible wire symbol (a plain string), so a
    /// recorded keystroke sequence is interchangeable with the trainer's event
    /// log: `<bs>` / `<nl>` for control tokens, the character otherwise.
    public enum Token: Sendable, Equatable, Codable {
        case character(Character)
        case backspace
        case newline

        /// The Python-compatible wire symbol for this token (`<bs>` / `<nl>`
        /// for control tokens, the character itself otherwise).
        public var symbol: String {
            switch self {
            case .character(let character): return String(character)
            case .backspace: return "<bs>"
            case .newline: return "<nl>"
            }
        }

        /// Reconstruct a token from its wire symbol. A multi-character non-token
        /// string is invalid input.
        public init(symbol: String) throws {
            switch symbol {
            case "<bs>": self = .backspace
            case "<nl>": self = .newline
            default:
                guard symbol.count == 1, let character = symbol.first else {
                    throw DecodingError.dataCorrupted(
                        DecodingError.Context(
                            codingPath: [],
                            debugDescription: "Invalid keystroke symbol: \(symbol)"
                        )
                    )
                }
                self = .character(character)
            }
        }

        public init(from decoder: any Decoder) throws {
            let container = try decoder.singleValueContainer()
            try self.init(symbol: container.decode(String.self))
        }

        public func encode(to encoder: any Encoder) throws {
            var container = encoder.singleValueContainer()
            try container.encode(symbol)
        }
    }

    /// Seconds since the attempt's first keystroke (parity: Python's `t`).
    public let offsetSeconds: Double
    public let token: Token

    public init(offsetSeconds: Double, token: Token) {
        self.offsetSeconds = offsetSeconds
        self.token = token
    }

    /// Convenience: a literal character keystroke.
    public static func character(_ character: Character, at offsetSeconds: Double) -> Keystroke {
        Keystroke(offsetSeconds: offsetSeconds, token: .character(character))
    }

    public static func backspace(at offsetSeconds: Double) -> Keystroke {
        Keystroke(offsetSeconds: offsetSeconds, token: .backspace)
    }

    public static func newline(at offsetSeconds: Double) -> Keystroke {
        Keystroke(offsetSeconds: offsetSeconds, token: .newline)
    }
}
