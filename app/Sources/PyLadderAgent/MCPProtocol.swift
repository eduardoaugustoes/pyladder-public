import Foundation

/// The JSON-RPC surface an MCP client actually speaks.
///
/// **Built against the legacy handshake, deliberately.** The published spec is
/// `2026-07-28`, which replaces `initialize` with `server/discover` plus
/// per-request `_meta`. Captured bytes from the real client show it still
/// sends:
///
/// ```json
/// {"method":"initialize","params":{"protocolVersion":"2025-11-25",…},"jsonrpc":"2.0","id":0}
/// ```
///
/// Building to the current spec would produce a server nothing can connect to.
/// Two details from those bytes matter: request `id` starts at **0**, so any
/// falsy-id check silently breaks, and key order is `method,params,jsonrpc,id`,
/// so nothing may be parsed positionally.
///
/// Uses `JSONSerialization` rather than `Codable`: MCP payloads are arbitrary
/// JSON, and the official Swift SDK spends hundreds of lines building a
/// `Value` type to express what `[String: Any]` already does.
public enum MCPProtocol {
    /// The version negotiated with the client. Echoed back from `initialize`.
    public static let protocolVersion = "2025-11-25"
    public static let serverName = "pyladder"
    public static let serverVersion = "1.0.0"

    // MARK: Requests

    /// One parsed message.
    ///
    /// A message with **no `id` is a notification** and must never be answered
    /// — replying to one is a protocol violation that some clients treat as
    /// fatal.
    ///
    /// Carries its params as raw JSON rather than as `[String: Any]` so the
    /// whole value is `Sendable`: a request crosses from the network queue to
    /// the main actor, and Swift 6 is right to refuse to send a bag of `Any`
    /// across that boundary. Decoding happens on the far side, where the data
    /// is used.
    public struct Request: Sendable {
        public let method: String
        public let id: RequestID?
        private let rawParams: Data

        public var isNotification: Bool { id == nil }

        public var params: [String: Any] {
            (try? JSONSerialization.jsonObject(with: rawParams)) as? [String: Any] ?? [:]
        }

        init(method: String, rawParams: Data, id: RequestID?) {
            self.method = method
            self.rawParams = rawParams
            self.id = id
        }
    }

    /// A JSON-RPC id, which the spec allows to be a number or a string.
    ///
    /// Modelled explicitly rather than as `Any` so it can cross actors, and so
    /// `0` stays distinguishable from absent — the first request every client
    /// sends carries id `0`.
    public enum RequestID: Sendable, Equatable, ExpressibleByIntegerLiteral,
                           ExpressibleByStringLiteral {
        case number(Int)
        case string(String)

        public init(integerLiteral value: Int) { self = .number(value) }
        public init(stringLiteral value: String) { self = .string(value) }

        var jsonValue: Any {
            switch self {
            case .number(let value): value
            case .string(let value): value
            }
        }

        init?(_ value: Any?) {
            switch value {
            case let number as Int: self = .number(number)
            case let number as NSNumber: self = .number(number.intValue)
            case let text as String: self = .string(text)
            default: return nil
            }
        }
    }

    public enum ParseError: Error {
        case notAnObject
        /// Batching was removed from MCP in 2025-06-18; a top-level array is
        /// no longer legal and is rejected rather than half-supported.
        case batchNotSupported
    }

    public static func parse(_ data: Data) throws -> Request {
        let json = try JSONSerialization.jsonObject(with: data)
        if json is [Any] { throw ParseError.batchNotSupported }
        guard let object = json as? [String: Any],
              let method = object["method"] as? String else {
            throw ParseError.notAnObject
        }
        let params = object["params"] as? [String: Any] ?? [:]
        return Request(
            method: method,
            rawParams: (try? JSONSerialization.data(withJSONObject: params)) ?? Data("{}".utf8),
            // Distinguishes "absent" from "zero". `id: 0` is the first request
            // every client sends.
            id: RequestID(object["id"])
        )
    }

    // MARK: Responses

    public static func result(_ value: [String: Any], id: RequestID?) -> Data {
        encode(["jsonrpc": "2.0", "id": id?.jsonValue ?? NSNull(), "result": value])
    }

    public static func error(code: Int, message: String, id: RequestID?) -> Data {
        encode([
            "jsonrpc": "2.0",
            "id": id?.jsonValue ?? NSNull(),
            "error": ["code": code, "message": message],
        ])
    }

    /// A tool that failed, as opposed to a protocol error.
    ///
    /// Returned as a *successful* response carrying `isError: true`, which is
    /// what lets the model read the reason and correct itself. A JSON-RPC error
    /// would be handled by the client's transport and never reach the model.
    public static func toolFailure(_ message: String, id: RequestID?) -> Data {
        result([
            "content": [["type": "text", "text": message]],
            "isError": true,
        ], id: id)
    }

    public static func toolSuccess(_ text: String, id: RequestID?) -> Data {
        result([
            "content": [["type": "text", "text": text]],
            "isError": false,
        ], id: id)
    }

    private static func encode(_ object: [String: Any]) -> Data {
        (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
    }

    // MARK: Standard errors

    public enum Code {
        public static let parseError = -32_700
        public static let invalidRequest = -32_600
        public static let methodNotFound = -32_601
        public static let invalidParams = -32_602
        public static let internalError = -32_603
    }
}
