import Foundation
import Testing
@testable import PyLadderAgent
@testable import PyLadderDocument

/// The whole agent surface, driven over a real socket the way a client drives
/// it: handshake, discover the tools, read the live buffer, edit it, save it.
///
/// Every piece of this is covered in isolation elsewhere. This exists because
/// the pieces being individually right does not mean a client can connect —
/// and "a client can connect" is the entire feature.
@Suite("An agent can actually connect and work", .serialized)
struct AgentEndToEndTests {

    @MainActor
    private final class Workspace: AgentWorkspace {
        var agentDocuments: [TextDocument] = []
    }

    /// A live server over a real port, with one open document.
    @MainActor
    private func withLiveServer(
        seed: String = "def add(a, b):\n    return 0\n",
        _ body: (URL, String, TextDocument, URL) async throws -> Void
    ) async throws {
        let directory = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-e2e-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: directory) }

        let file = directory.appendingPathComponent("calc.py")
        try Data(seed.utf8).write(to: file)

        let workspace = Workspace()
        let document = try TextDocument(contentsOf: file)
        workspace.agentDocuments = [document]

        let router = MCPRouter(tools: MCPToolHandler(workspace: workspace))
        let server = MCPServer { request in
            await MainActor.run { router.handle(request) }
        }
        try server.start()
        defer { server.stop() }

        for _ in 0..<50 where server.port == nil {
            try await Task.sleep(for: .milliseconds(20))
        }
        let endpoint = try #require(server.endpoint.flatMap(URL.init(string:)))

        try await body(endpoint, server.token, document, file)
    }

    private func post(
        _ body: String, to endpoint: URL, token: String
    ) async throws -> String {
        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.httpBody = Data(body.utf8)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 5
        let (data, _) = try await URLSession.shared.data(for: request)
        return String(decoding: data, as: UTF8.self)
    }

    @Test("a client completes the handshake the real one sends")
    @MainActor
    func completesTheHandshake() async throws {
        try await withLiveServer { endpoint, token, _, _ in
            let response = try await post(#"""
                {"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{}},"jsonrpc":"2.0","id":0}
                """#, to: endpoint, token: token)

            #expect(response.contains("2025-11-25"))
            #expect(response.contains("\"id\":0"), "id 0 must come back as an id")
            #expect(response.contains("pyladder"))
        }
    }

    @Test("read, edit and save work over the wire")
    @MainActor
    func completesAnEditCycle() async throws {
        try await withLiveServer { endpoint, token, document, file in
            // Read the live buffer.
            let read = try await post("""
                {"method":"tools/call","params":{"name":"read_file","arguments":{"path":"\(file.path)"}},"jsonrpc":"2.0","id":1}
                """, to: endpoint, token: token)
            #expect(read.contains("return 0"))

            // Edit it.
            let edit = try await post("""
                {"method":"tools/call","params":{"name":"edit_file","arguments":{"path":"\(file.path)","old_text":"return 0","new_text":"return a + b"}},"jsonrpc":"2.0","id":2}
                """, to: endpoint, token: token)
            #expect(edit.contains("Edited"))
            #expect(document.text.contains("return a + b"))

            // In memory, not yet on disk — the point of hosting this in the app.
            let onDisk = try String(contentsOf: file, encoding: .utf8)
            #expect(onDisk.contains("return 0"), "an edit must not silently write")

            // Save it.
            let save = try await post("""
                {"method":"tools/call","params":{"name":"save_file","arguments":{"path":"\(file.path)"}},"jsonrpc":"2.0","id":3}
                """, to: endpoint, token: token)
            #expect(save.contains("Saved"))
            #expect(try String(contentsOf: file, encoding: .utf8).contains("return a + b"))
        }
    }

    @Test("a file the editor does not have open is unreachable")
    @MainActor
    func cannotReachClosedFiles() async throws {
        try await withLiveServer { endpoint, token, _, _ in
            let response = try await post(#"""
                {"method":"tools/call","params":{"name":"read_file","arguments":{"path":"/etc/passwd"}},"jsonrpc":"2.0","id":1}
                """#, to: endpoint, token: token)

            #expect(response.contains("\"isError\":true"))
        }
    }

    @Test("an ambiguous edit is refused over the wire too")
    @MainActor
    func refusesAmbiguousEdits() async throws {
        try await withLiveServer(seed: "x = 1\ny = 1\n") { endpoint, token, document, _ in
            let before = document.text
            let response = try await post("""
                {"method":"tools/call","params":{"name":"edit_file","arguments":{"path":"\(document.url.path)","old_text":"= 1","new_text":"= 2"}},"jsonrpc":"2.0","id":1}
                """, to: endpoint, token: token)

            #expect(response.contains("\"isError\":true"))
            #expect(document.text == before, "nothing may change")
        }
    }

    @Test("the tools a client discovers are the tools that work")
    @MainActor
    func advertisesWorkingTools() async throws {
        try await withLiveServer { endpoint, token, _, _ in
            let response = try await post(
                #"{"method":"tools/list","params":{},"jsonrpc":"2.0","id":1}"#,
                to: endpoint, token: token
            )

            for tool in ["list_open_files", "read_file", "edit_file", "save_file"] {
                #expect(response.contains(tool), "\(tool) must be advertised")
            }
        }
    }
}

@Suite("An agent edit is observable by the UI", .serialized)
struct AgentEditObservabilityTests {

    @MainActor
    private final class Workspace: AgentWorkspace {
        var agentDocuments: [TextDocument] = []
    }

    @Test("the document's revision moves so a view can notice")
    @MainActor
    func revisionChangesOnAgentEdit() throws {
        // The screen syncs by watching `revision`. If an agent edit did not
        // move it, the editor would keep showing stale text and the next
        // keystroke would overwrite the agent's work — which is exactly what
        // happened before the sync existed.
        let directory = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("observe-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = directory.appendingPathComponent("calc.py")
        try Data("def add(a, b):\n    return 0\n".utf8).write(to: file)

        let workspace = Workspace()
        let document = try TextDocument(contentsOf: file)
        workspace.agentDocuments = [document]

        let before = document.revision
        let handler = MCPToolHandler(workspace: workspace)
        _ = handler.call(name: "edit_file", arguments: [
            "path": file.path,
            "old_text": "return 0",
            "new_text": "return a + b",
        ], id: 1)

        #expect(document.revision > before, "a view watching revision must see the change")
        #expect(document.text.contains("return a + b"))
    }

    @Test("an agent edit marks the document dirty so the tab shows it")
    @MainActor
    func agentEditIsDirty() throws {
        let directory = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("observe-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = directory.appendingPathComponent("calc.py")
        try Data("x = 1\n".utf8).write(to: file)

        let workspace = Workspace()
        let document = try TextDocument(contentsOf: file)
        workspace.agentDocuments = [document]
        #expect(!document.isDirty)

        let handler = MCPToolHandler(workspace: workspace)
        _ = handler.call(name: "edit_file", arguments: [
            "path": file.path, "old_text": "x = 1", "new_text": "x = 2",
        ], id: 1)

        #expect(document.isDirty, "the unsaved dot must appear for an agent's edit too")
        #expect(document.agentTouched, "and Run must know to ask before executing it")
    }
}
