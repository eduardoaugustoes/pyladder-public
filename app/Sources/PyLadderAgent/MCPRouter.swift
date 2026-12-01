import Foundation

/// Routes one MCP request to its answer.
///
/// Kept apart from the HTTP server so the whole protocol can be tested by
/// handing it bytes and reading bytes back — no sockets, no ports, no waiting.
/// The server's job is to move bytes; this one's is to decide what they mean.
@MainActor
public final class MCPRouter {
    private let tools: MCPToolHandler

    public init(tools: MCPToolHandler) {
        self.tools = tools
    }

    public func handle(_ request: MCPProtocol.Request) -> Data {
        switch request.method {
        case "initialize":
            return initialize(request)

        case "tools/list":
            return MCPProtocol.result(["tools": MCPTools.definitions], id: request.id)

        case "tools/call":
            guard let name = request.params["name"] as? String else {
                return MCPProtocol.error(
                    code: MCPProtocol.Code.invalidParams,
                    message: "tools/call needs a name",
                    id: request.id
                )
            }
            let arguments = request.params["arguments"] as? [String: Any] ?? [:]
            return tools.call(name: name, arguments: arguments, id: request.id)

        case "ping":
            return MCPProtocol.result([:], id: request.id)

        default:
            return MCPProtocol.error(
                code: MCPProtocol.Code.methodNotFound,
                message: "Unknown method: \(request.method)",
                id: request.id
            )
        }
    }

    /// The handshake.
    ///
    /// Echoes back the client's own `protocolVersion` when it sends one.
    /// Insisting on ours would refuse a client that is otherwise perfectly able
    /// to talk to us, and the version the client picked is the one it knows how
    /// to speak.
    private func initialize(_ request: MCPProtocol.Request) -> Data {
        let requested = request.params["protocolVersion"] as? String
        return MCPProtocol.result([
            "protocolVersion": requested ?? MCPProtocol.protocolVersion,
            "capabilities": ["tools": [:] as [String: Any]],
            "serverInfo": [
                "name": MCPProtocol.serverName,
                "version": MCPProtocol.serverVersion,
            ],
        ], id: request.id)
    }
}
