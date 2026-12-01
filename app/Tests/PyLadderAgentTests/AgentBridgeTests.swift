import Foundation
import Testing
@testable import PyLadderAgent
@testable import PyLadderDocument

/// The path a click on the Agent toggle actually takes.
///
/// Everything below it was already covered — the protocol, the tools, the
/// server over a real socket. This is the piece in between, which is what turns
/// the feature on, and it had never been exercised: the tests reached the
/// server by constructing it directly, so the code the button runs was the one
/// part nobody had checked.
@Suite("Turning the agent on", .serialized)
@MainActor
struct AgentBridgeTests {

    private final class Workspace: AgentWorkspace {
        var agentDocuments: [TextDocument] = []
    }

    /// Wait for the listener, which reports its port asynchronously.
    private func ready(_ bridge: AgentBridge) async -> Bool {
        for _ in 0..<100 {
            if bridge.endpoint != nil { return true }
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(20))
        }
        return bridge.endpoint != nil
    }

    @Test("it starts off")
    func startsDisabled() {
        // A server nobody switched on cannot be attacked, and the equivalent
        // one shipped enabled and unauthenticated as CVE-2025-49596.
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)

        #expect(!bridge.isEnabled)
        #expect(bridge.endpoint == nil)
        #expect(bridge.token == nil)
        #expect(bridge.connectCommand == nil)
    }

    @Test("enabling publishes an endpoint and a token")
    func enablePublishesConnectionDetails() async {
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)
        bridge.enable()

        #expect(bridge.isEnabled)
        #expect(await ready(bridge), "the endpoint never appeared")
        #expect(bridge.endpoint?.hasPrefix("http://127.0.0.1:") == true,
                "anything reachable off-host is the vulnerability")
        #expect(bridge.token?.isEmpty == false)
        #expect(bridge.lastError == nil)
    }

    @Test("the connect command is one a client can actually use")
    func connectCommandIsUsable() async {
        // A feature nobody can connect to might as well not exist, so the menu
        // hands over the exact line rather than describing it.
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)
        bridge.enable()
        _ = await ready(bridge)

        let command = bridge.connectCommand ?? ""
        #expect(command.contains("claude mcp add"))
        #expect(command.contains("--transport http"))
        #expect(command.contains(bridge.endpoint ?? "\u{0}"))
        #expect(command.contains(bridge.token ?? "\u{0}"))
        #expect(command.contains("Authorization: Bearer"))
    }

    @Test("a client can reach the workspace through the enabled bridge")
    func servesTheWorkspace() async throws {
        // The whole point: clicking the toggle exposes the open files, and
        // nothing else, to a real HTTP client.
        let directory = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("bridge-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = directory.appendingPathComponent("main.py")
        try Data("x = 1\n".utf8).write(to: file)

        let workspace = Workspace()
        workspace.agentDocuments = [try TextDocument(contentsOf: file)]

        let bridge = AgentBridge(session: workspace)
        bridge.enable()
        _ = await ready(bridge)

        let endpoint = try #require(bridge.endpoint.flatMap(URL.init(string:)))
        let token = try #require(bridge.token)

        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.httpBody = Data(#"""
            {"method":"tools/call","params":{"name":"list_open_files","arguments":{}},"jsonrpc":"2.0","id":1}
            """#.utf8)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 5

        let (data, _) = try await URLSession.shared.data(for: request)
        let body = String(decoding: data, as: UTF8.self)

        #expect(body.contains("main.py"), "the client must see the open file")
    }

    @Test("turning it off closes the port")
    func disableStopsServing() async throws {
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)
        bridge.enable()
        _ = await ready(bridge)
        let endpoint = try #require(bridge.endpoint.flatMap(URL.init(string:)))

        bridge.disable()

        #expect(!bridge.isEnabled)
        #expect(bridge.endpoint == nil)
        #expect(bridge.token == nil)

        // The port must genuinely stop answering, not merely be forgotten.
        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        request.httpBody = Data(#"{"method":"ping","jsonrpc":"2.0","id":1}"#.utf8)
        request.timeoutInterval = 2

        do {
            _ = try await URLSession.shared.data(for: request)
            Issue.record("the server answered after being turned off")
        } catch {
            // Connection refused is the expected outcome.
        }
    }

    @Test("enabling twice does not start a second server")
    func enableIsIdempotent() async {
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)
        bridge.enable()
        _ = await ready(bridge)
        let first = bridge.endpoint

        bridge.enable()

        #expect(bridge.endpoint == first, "a second click must not move the port")
    }

    @Test("a vanished workspace reports rather than doing nothing")
    func reportsAMissingWorkspace() {
        // The bridge holds its workspace weakly. When it is gone, enabling used
        // to return silently — the toggle appeared to do nothing at all and
        // left no trace of why, which is the worst way for a switch to fail.
        let bridge: AgentBridge
        do {
            let transient = Workspace()
            bridge = AgentBridge(session: transient)
        }

        bridge.enable()

        #expect(!bridge.isEnabled)
        #expect(bridge.lastError != nil, "the failure must be visible")
    }

    @Test("it can be turned on again after being turned off")
    func canBeRestarted() async {
        // Held, because the bridge's reference is weak — in the app the
        // session is @State and outlives the bridge.
        let workspace = Workspace()
        let bridge = AgentBridge(session: workspace)
        bridge.enable()
        _ = await ready(bridge)
        let firstToken = bridge.token

        bridge.disable()
        bridge.enable()
        _ = await ready(bridge)

        #expect(bridge.isEnabled)
        // A fresh token each time: one that outlives a session is a credential
        // to steal.
        #expect(bridge.token != firstToken)
    }
}
