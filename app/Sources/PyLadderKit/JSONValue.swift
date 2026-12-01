import Foundation

/// A minimal JSON value model used only inside the sidecar transport.
///
/// The protocol is dynamic — the server's `result` shape varies per method and
/// error envelopes differ from success ones — so a fixed `Codable` struct per
/// message would be brittle. `JSONValue` lets the client build requests and
/// read responses field-by-field, with `intValue`/`stringValue`/… accessors
/// that return nil on a type mismatch (so decoding failures become typed
/// `SidecarError.malformedResponse`, never a crash).
enum JSONValue: Sendable, Equatable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    /// Subscript into an object by key, returning `.null` for a missing key or a
    /// non-object — so chained reads never trap.
    subscript(_ key: String) -> JSONValue {
        if case .object(let members) = self, let value = members[key] {
            return value
        }
        return .null
    }

    var stringValue: String? {
        if case .string(let value) = self { return value }
        return nil
    }

    var boolValue: Bool? {
        if case .bool(let value) = self { return value }
        return nil
    }

    var intValue: Int? {
        switch self {
        case .int(let value): return value
        case .double(let value): return Int(value)
        default: return nil
        }
    }

    var doubleValue: Double? {
        switch self {
        case .double(let value): return value
        case .int(let value): return Double(value)
        default: return nil
        }
    }

    var arrayValue: [JSONValue]? {
        if case .array(let value) = self { return value }
        return nil
    }

    var objectValue: [String: JSONValue]? {
        if case .object(let value) = self { return value }
        return nil
    }

    /// Project into the public `AtomValue` scalar (used for pool values that may
    /// be any JSON scalar).
    var atomValue: AtomValue {
        switch self {
        case .null: return .null
        case .bool(let value): return .bool(value)
        case .int(let value): return .int(value)
        case .double(let value): return .double(value)
        case .string(let value): return .string(value)
        case .array, .object: return .null
        }
    }

    init(atomValue: AtomValue) {
        switch atomValue {
        case .null: self = .null
        case .bool(let value): self = .bool(value)
        case .int(let value): self = .int(value)
        case .double(let value): self = .double(value)
        case .string(let value): self = .string(value)
        }
    }

    // MARK: Serialization

    /// Parse one JSON line into a `JSONValue`.
    static func parse(line: String) throws -> JSONValue {
        let data = Data(line.utf8)
        let object = try JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed])
        return JSONValue(foundation: object)
    }

    /// Serialize this value to a single-line JSON string (no trailing newline;
    /// the writer adds it).
    func serializedLine() throws -> String {
        let data = try JSONSerialization.data(
            withJSONObject: foundationObject, options: [.sortedKeys, .fragmentsAllowed]
        )
        return String(decoding: data, as: UTF8.self)
    }

    private init(foundation object: Any) {
        switch object {
        case let value as [Any]:
            self = .array(value.map(JSONValue.init(foundation:)))
        case let value as [String: Any]:
            self = .object(value.mapValues(JSONValue.init(foundation:)))
        case let value as String:
            self = .string(value)
        case let value as NSNumber:
            self = JSONValue(number: value)
        default:
            self = .null
        }
    }

    private init(number: NSNumber) {
        // Distinguish bool, int, and double from an NSNumber.
        if CFGetTypeID(number) == CFBooleanGetTypeID() {
            self = .bool(number.boolValue)
        } else if number.stringValue.contains(".") || number.stringValue.contains("e") {
            self = .double(number.doubleValue)
        } else {
            self = .int(number.intValue)
        }
    }

    private var foundationObject: Any {
        switch self {
        case .null: return NSNull()
        case .bool(let value): return value
        case .int(let value): return value
        case .double(let value): return value
        case .string(let value): return value
        case .array(let values): return values.map(\.foundationObject)
        case .object(let members): return members.mapValues(\.foundationObject)
        }
    }
}
