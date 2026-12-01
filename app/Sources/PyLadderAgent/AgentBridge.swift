import Foundation
import Observation
import PyLadderAgent
import PyLadderDocument

/// Owns the MCP server's lifetime and the state the UI shows about it.
///
/// **Off by default.** The server hands an agent read and write access to
/// whatever the editor has open; a server nobody switched on cannot be
/// attacked, and the one that shipped carelessly (CVE-2025-49596, CVSS 9.4)
/// was reachable precisely because it was on and unauthenticated.
@MainActor
@Observable
public final class AgentBridge {
    public private(set) var isEnabled = false
    public private(set) var endpoint: String?
    public private(set) var token: String?
    public private(set) var lastError: String?

    private var server: MCPServer?
    private weak var session: (any AgentWorkspace)?

    public init(session: any AgentWorkspace) {
        self.session = session
    }

    /// The command that connects Claude Code to this window.
    ///
    /// Shown rather than explained: a copyable line is the difference between a
    /// feature someone uses and one they read about.
    public var connectCommand: String? {
        guard let endpoint, let token else { return nil }
        return "claude mcp add --transport http pyladder \(endpoint) "
            + "--header \"Authorization: Bearer \(token)\""
    }

    public func enable() {
        guard !isEnabled else { return }
        // A vanished workspace is reported rather than ignored. This used to
        // share a `guard` with the already-enabled check and return silently,
        // so the toggle would appear to do nothing at all and leave no trace of
        // why — the worst way for a switch to fail.
        guard let session else {
            lastError = "The workspace is no longer available."
            return
        }

        let handler = MCPToolHandler(workspace: session)
        let router = MCPRouter(tools: handler)

        // The handler hops to the main actor for every document touch, because
        // the text is main-actor state and there is no safe way to read it from
        // the network queue.
        let server = MCPServer { request in
            await MainActor.run { router.handle(request) }
        }

        do {
            try server.start()
            self.server = server
            isEnabled = true
            lastError = nil
            // The listener reports its port asynchronously.
            Task { await publishEndpoint(of: server) }
        } catch {
            lastError = "Couldn't start the agent server: \(error.localizedDescription)"
        }
    }

    public func disable() {
        server?.stop()
        server = nil
        isEnabled = false
        endpoint = nil
        token = nil
    }

    private func publishEndpoint(of server: MCPServer) async {
        for _ in 0..<50 where server.port == nil {
            try? await Task.sleep(for: .milliseconds(20))
        }
        guard server.port != nil else {
            lastError = "The agent server never became ready."
            disable()
            return
        }
        endpoint = server.endpoint
        token = server.token
    }
}
