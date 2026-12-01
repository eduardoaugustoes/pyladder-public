import Foundation
import Testing
@testable import PyLadderAgent
@testable import PyLadderDocument

/// A workspace with whatever documents a test needs.
@MainActor
private final class FakeWorkspace: AgentWorkspace {
    var agentDocuments: [TextDocument] = []
}

@MainActor
private struct Fixture {
    let root: URL
    let workspace = FakeWorkspace()

    init(_ files: [String: String]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-agent-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for (name, contents) in files {
            let url = root.appendingPathComponent(name)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data(contents.utf8).write(to: url)
        }
    }

    func open(_ name: String) -> TextDocument {
        let document = try! TextDocument(contentsOf: root.appendingPathComponent(name))
        workspace.agentDocuments.append(document)
        return document
    }

    func url(_ name: String) -> URL { root.appendingPathComponent(name) }
    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

/// The text of a tool response, and whether it reported failure.
private func decode(_ data: Data) throws -> (text: String, isError: Bool) {
    let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]
    let result = json?["result"] as? [String: Any]
    let content = result?["content"] as? [[String: Any]]
    return (
        content?.first?["text"] as? String ?? "",
        result?["isError"] as? Bool ?? false
    )
}

@Suite("An agent reaches open documents and nothing else")
@MainActor
struct MCPToolHandlerTests {

    @Test("listing shows the open files and their unsaved state")
    func listsOpenFiles() throws {
        let fixture = Fixture(["a.py": "x = 1\n", "b.py": "y = 2\n"])
        defer { fixture.cleanUp() }
        _ = fixture.open("a.py")
        let second = fixture.open("b.py")
        second.recordHumanEdit(text: "y = 3\n")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "list_open_files", arguments: [:], id: 1
        ))

        #expect(response.text.contains("a.py"))
        #expect(response.text.contains("b.py (unsaved changes)"))
    }

    @Test("an empty workspace says what to do about it")
    func emptyWorkspaceIsInstructive() throws {
        // A model can act on "open a file first"; it cannot act on "error".
        let fixture = Fixture([:])
        defer { fixture.cleanUp() }

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "list_open_files", arguments: [:], id: 1
        ))

        #expect(response.text.lowercased().contains("open"))
    }

    @Test("reading returns unsaved text, not what is on disk")
    func readsTheLiveBuffer() throws {
        // The whole reason the server lives in the app: the agent sees what
        // the human sees, which is not necessarily what was written.
        let fixture = Fixture(["a.py": "on disk\n"])
        defer { fixture.cleanUp() }
        let document = fixture.open("a.py")
        document.recordHumanEdit(text: "unsaved\n")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "read_file", arguments: ["path": fixture.url("a.py").path], id: 1
        ))

        #expect(response.text == "unsaved\n")
    }

    @Test("a file that is not open is refused, with the open ones listed")
    func refusesClosedFiles() throws {
        // The agent cannot open files. Everything it touches is something the
        // human already has on screen.
        let fixture = Fixture(["a.py": "x = 1\n", "secret.py": "password\n"])
        defer { fixture.cleanUp() }
        _ = fixture.open("a.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "read_file", arguments: ["path": fixture.url("secret.py").path], id: 1
        ))

        #expect(response.isError)
        #expect(response.text.contains("not open"))
        #expect(response.text.contains("a.py"), "and it says what IS open")
    }

    @Test("a path outside the workspace is refused")
    func refusesArbitraryPaths() throws {
        let fixture = Fixture(["a.py": "x = 1\n"])
        defer { fixture.cleanUp() }
        _ = fixture.open("a.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "read_file", arguments: ["path": "/etc/passwd"], id: 1
        ))

        #expect(response.isError)
    }

    @Test("an edit applies to the live buffer")
    func editsTheBuffer() throws {
        let fixture = Fixture(["a.py": "def add(a, b):\n    return 0\n"])
        defer { fixture.cleanUp() }
        let document = fixture.open("a.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(name: "edit_file", arguments: [
            "path": fixture.url("a.py").path,
            "old_text": "return 0",
            "new_text": "return a + b",
        ], id: 1))

        #expect(!response.isError)
        #expect(document.text.contains("return a + b"))
        #expect(document.isDirty, "the edit is in memory, not yet on disk")
    }

    @Test("an ambiguous anchor is refused and says how to fix it")
    func refusesAmbiguousEdits() throws {
        // Picking between two matches would be a coin flip on someone's source.
        let fixture = Fixture(["a.py": "x = 1\ny = 1\nz = 1\n"])
        defer { fixture.cleanUp() }
        let document = fixture.open("a.py")
        let before = document.text

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(name: "edit_file", arguments: [
            "path": fixture.url("a.py").path,
            "old_text": "= 1",
            "new_text": "= 2",
        ], id: 1))

        #expect(response.isError)
        // Counting stops at two: ambiguity is decided by the second match, and
        // scanning the rest of the file would buy nothing but a bigger number.
        #expect(response.text.contains("2 times"))
        #expect(response.text.contains("more surrounding lines"),
                "the message must say what to do, not just what went wrong")
        #expect(document.text == before, "nothing may change")
    }

    @Test("a missing anchor is refused and suggests re-reading")
    func refusesMissingAnchor() throws {
        let fixture = Fixture(["a.py": "x = 1\n"])
        defer { fixture.cleanUp() }
        _ = fixture.open("a.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(name: "edit_file", arguments: [
            "path": fixture.url("a.py").path,
            "old_text": "not present",
            "new_text": "whatever",
        ], id: 1))

        #expect(response.isError)
        #expect(response.text.contains("Read the file again"))
    }

    @Test("saving writes the buffer to disk")
    func savesToDisk() throws {
        let fixture = Fixture(["a.py": "old\n"])
        defer { fixture.cleanUp() }
        let document = fixture.open("a.py")
        document.recordHumanEdit(text: "new\n")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "save_file", arguments: ["path": fixture.url("a.py").path], id: 1
        ))

        #expect(!response.isError)
        #expect(try String(contentsOf: fixture.url("a.py"), encoding: .utf8) == "new\n")
    }

    @Test("a save that would clobber an external change is refused")
    func refusesToClobber() throws {
        // The agent gets the same protection the human does.
        let fixture = Fixture(["a.py": "original\n"])
        defer { fixture.cleanUp() }
        let document = fixture.open("a.py")
        document.recordHumanEdit(text: "agent's version\n")
        try Data("someone else's version\n".utf8).write(to: fixture.url("a.py"))

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "save_file", arguments: ["path": fixture.url("a.py").path], id: 1
        ))

        #expect(response.isError)
        #expect(response.text.contains("NOT overwritten"))
        #expect(try String(contentsOf: fixture.url("a.py"), encoding: .utf8)
            == "someone else's version\n")
    }

    @Test("a bare filename resolves when it is unambiguous")
    func acceptsBareFilenames() throws {
        // A model working from a listing will often send the short form, and
        // refusing over that would be pedantry rather than safety.
        let fixture = Fixture(["src/a.py": "x = 1\n"])
        defer { fixture.cleanUp() }
        _ = fixture.open("src/a.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "read_file", arguments: ["path": "a.py"], id: 1
        ))

        #expect(!response.isError)
    }

    @Test("an ambiguous bare filename is refused")
    func refusesAmbiguousFilenames() throws {
        // Two open `__init__.py` must not resolve to whichever came first.
        let fixture = Fixture([
            "pkg/__init__.py": "a\n",
            "pkg/sub/__init__.py": "b\n",
        ])
        defer { fixture.cleanUp() }
        _ = fixture.open("pkg/__init__.py")
        _ = fixture.open("pkg/sub/__init__.py")

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let response = try decode(handler.call(
            name: "read_file", arguments: ["path": "__init__.py"], id: 1
        ))

        #expect(response.isError)
    }

    @Test("an unknown tool is a protocol error, not a tool failure")
    func unknownToolIsAProtocolError() throws {
        let fixture = Fixture([:])
        defer { fixture.cleanUp() }

        let handler = MCPToolHandler(workspace: fixture.workspace)
        let data = handler.call(name: "delete_everything", arguments: [:], id: 1)
        let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]

        #expect(json?["error"] != nil, "a tool that does not exist is a protocol error")
    }
}

@Suite("The MCP handshake and routing")
@MainActor
struct MCPRouterTests {

    private func makeRouter() -> MCPRouter {
        MCPRouter(tools: MCPToolHandler(workspace: FakeWorkspace()))
    }

    @Test("initialize echoes the version the client asked for")
    func echoesClientVersion() throws {
        // Insisting on our own would refuse a client that can otherwise talk to
        // us perfectly well.
        let router = makeRouter()
        let request = try MCPProtocol.parse(Data(#"""
            {"method":"initialize","params":{"protocolVersion":"2025-11-25"},"jsonrpc":"2.0","id":0}
            """#.utf8))

        let json = try JSONSerialization.jsonObject(with: router.handle(request))
            as? [String: Any]
        let result = json?["result"] as? [String: Any]

        #expect(result?["protocolVersion"] as? String == "2025-11-25")
        #expect((result?["serverInfo"] as? [String: Any])?["name"] as? String == "pyladder")
    }

    @Test("the id is echoed, including id 0")
    func echoesIdZero() throws {
        let router = makeRouter()
        let request = try MCPProtocol.parse(Data(#"""
            {"method":"ping","params":{},"jsonrpc":"2.0","id":0}
            """#.utf8))

        let json = try JSONSerialization.jsonObject(with: router.handle(request))
            as? [String: Any]

        #expect(json?["id"] as? Int == 0, "id 0 is an id, not an absent one")
    }

    @Test("tools/list advertises every tool")
    func listsTools() throws {
        let router = makeRouter()
        let request = try MCPProtocol.parse(Data(#"""
            {"method":"tools/list","params":{},"jsonrpc":"2.0","id":1}
            """#.utf8))

        let json = try JSONSerialization.jsonObject(with: router.handle(request))
            as? [String: Any]
        let tools = (json?["result"] as? [String: Any])?["tools"] as? [[String: Any]]

        #expect(tools?.count == MCPTools.definitions.count)
        #expect(tools?.allSatisfy { $0["inputSchema"] != nil } == true)
    }

    @Test("an unknown method is method-not-found")
    func unknownMethod() throws {
        let router = makeRouter()
        let request = try MCPProtocol.parse(Data(#"""
            {"method":"resources/list","params":{},"jsonrpc":"2.0","id":2}
            """#.utf8))

        let json = try JSONSerialization.jsonObject(with: router.handle(request))
            as? [String: Any]

        #expect((json?["error"] as? [String: Any])?["code"] as? Int == -32_601)
    }
}
