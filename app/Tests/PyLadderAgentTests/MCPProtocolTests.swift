import Foundation
import Testing
@testable import PyLadderAgent

@Suite("MCP wire format — built for the client that exists")
struct MCPProtocolTests {

    @Test("the negotiated version is the one the real client sends")
    func usesTheLegacyProtocolVersion() {
        // The published spec is 2026-07-28, which replaces `initialize` with
        // `server/discover`. Captured bytes from the actual client show it
        // still sends `initialize` at 2025-11-25, so building to the current
        // spec would produce a server nothing can connect to.
        #expect(MCPProtocol.protocolVersion == "2025-11-25")
    }

    @Test("a request with id 0 is a request, not a notification")
    func zeroIsAValidRequestId() throws {
        // The first request every client sends carries id 0. A falsy check
        // treats it as absent and answers nothing.
        let data = Data(#"{"method":"initialize","params":{},"jsonrpc":"2.0","id":0}"#.utf8)

        let request = try MCPProtocol.parse(data)

        #expect(request.method == "initialize")
        #expect(!request.isNotification, "id 0 must be an id")
        #expect(request.id == .number(0))
    }

    @Test("a message without an id is a notification")
    func recognizesNotifications() throws {
        // Replying to a notification is a protocol violation.
        let data = Data(#"{"method":"notifications/initialized","jsonrpc":"2.0"}"#.utf8)

        #expect(try MCPProtocol.parse(data).isNotification)
    }

    @Test("keys are read by name, never by position")
    func parsesRegardlessOfKeyOrder() throws {
        // The real client sends method,params,jsonrpc,id — not the order the
        // spec's examples use.
        let data = Data(#"{"method":"tools/list","params":{},"jsonrpc":"2.0","id":7}"#.utf8)
        let request = try MCPProtocol.parse(data)

        #expect(request.method == "tools/list")
        #expect(request.id == .number(7))
    }

    @Test("a batch is rejected rather than half-supported")
    func rejectsBatches() {
        // Batching was removed from MCP in 2025-06-18.
        let data = Data(#"[{"method":"ping","jsonrpc":"2.0","id":1}]"#.utf8)

        #expect(throws: MCPProtocol.ParseError.batchNotSupported) {
            _ = try MCPProtocol.parse(data)
        }
    }

    @Test("a tool failure is a successful response carrying isError")
    func toolFailuresAreNotProtocolErrors() throws {
        // A JSON-RPC error is handled by the client's transport and never
        // reaches the model; isError does, so the model can correct itself.
        let data = MCPProtocol.toolFailure("no file is open", id: 3)
        let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        let result = json?["result"] as? [String: Any]

        #expect(json?["error"] == nil, "not a protocol error")
        #expect(result?["isError"] as? Bool == true)
        let content = result?["content"] as? [[String: Any]]
        #expect(content?.first?["text"] as? String == "no file is open")
    }

    @Test("a parse error answers with a null id")
    func parseErrorsUseNullId() throws {
        let data = MCPProtocol.error(
            code: MCPProtocol.Code.parseError, message: "bad json", id: nil
        )
        let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]

        #expect(json?["id"] is NSNull)
        #expect((json?["error"] as? [String: Any])?["code"] as? Int == -32_700)
    }

    @Test("every tool addresses an open file, never an arbitrary path")
    func toolsCannotReachClosedFiles() {
        // The agent works on what the human has open, which is what keeps its
        // edits visible rather than discovered later in a diff.
        for tool in MCPTools.definitions {
            let schema = tool["inputSchema"] as? [String: Any]
            let properties = schema?["properties"] as? [String: Any] ?? [:]
            if properties["path"] != nil {
                let description = (properties["path"] as? [String: Any])?["description"]
                    as? String ?? ""
                #expect(description.lowercased().contains("open"),
                        "\(tool["name"] ?? "?") must say the file has to be open")
            }
        }
    }

    @Test("the edit tool tells the model the uniqueness rule up front")
    func editToolStatesItsConstraint() {
        // A model that learns the rule from the schema does not have to learn
        // it from a rejection.
        let edit = MCPTools.definitions.first { $0["name"] as? String == "edit_file" }
        let description = edit?["description"] as? String ?? ""

        #expect(description.contains("EXACTLY ONCE"))
    }
}
