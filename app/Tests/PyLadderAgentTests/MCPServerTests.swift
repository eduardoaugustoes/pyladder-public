import Foundation
import Testing
@testable import PyLadderAgent

/// Drives the server over a real socket.
///
/// The protocol is tested without sockets elsewhere; this exists for the things
/// only a real connection exercises — the HTTP framing, and the three security
/// rules, which are the reason this feature is dangerous if it is wrong.
private struct Client {
    let endpoint: URL
    let token: String

    /// Send a raw body with whatever headers a test needs.
    func send(
        _ body: String,
        token: String? = nil,
        origin: String? = nil,
        method: String = "POST"
    ) async throws -> (status: Int, body: String) {
        var request = URLRequest(url: endpoint)
        request.httpMethod = method
        request.httpBody = Data(body.utf8)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let value = token ?? self.token as String? {
            request.setValue("Bearer \(value)", forHTTPHeaderField: "Authorization")
        }
        if let origin {
            request.setValue(origin, forHTTPHeaderField: "Origin")
        }
        request.timeoutInterval = 5

        let (data, response) = try await URLSession.shared.data(for: request)
        return (
            (response as? HTTPURLResponse)?.statusCode ?? 0,
            String(decoding: data, as: UTF8.self)
        )
    }
}

@Suite("The MCP server over a real socket", .serialized)
struct MCPServerTests {

    /// Start a server that echoes back what it was asked, so these tests are
    /// about transport rather than about tools.
    private func withServer(
        _ body: (Client) async throws -> Void
    ) async throws {
        let server = MCPServer { request in
            MCPProtocol.result(["method": request.method], id: request.id)
        }
        try server.start()
        defer { server.stop() }

        // The listener becomes ready asynchronously.
        for _ in 0..<50 where server.port == nil {
            try await Task.sleep(for: .milliseconds(20))
        }
        let endpoint = try #require(server.endpoint.flatMap(URL.init(string:)),
                                    "server never became ready")

        try await body(Client(endpoint: endpoint, token: server.token))
    }

    @Test("a valid request is answered")
    func answersValidRequests() async throws {
        try await withServer { client in
            let response = try await client.send(
                #"{"method":"ping","params":{},"jsonrpc":"2.0","id":1}"#
            )

            #expect(response.status == 200)
            #expect(response.body.contains("\"id\":1"))
        }
    }

    @Test("a request without the token is refused")
    func requiresTheToken() async throws {
        // The CVE this feature could have been: an unauthenticated localhost
        // MCP endpoint is remote code execution with the user's source as the
        // payload.
        try await withServer { client in
            var request = URLRequest(url: client.endpoint)
            request.httpMethod = "POST"
            request.httpBody = Data(#"{"method":"ping","jsonrpc":"2.0","id":1}"#.utf8)
            request.timeoutInterval = 5

            let (_, response) = try await URLSession.shared.data(for: request)

            #expect((response as? HTTPURLResponse)?.statusCode == 401)
        }
    }

    @Test("a wrong token is refused")
    func rejectsWrongToken() async throws {
        try await withServer { client in
            let response = try await client.send(
                #"{"method":"ping","jsonrpc":"2.0","id":1}"#,
                token: "not-the-token"
            )

            #expect(response.status == 401)
        }
    }

    @Test("anything carrying an Origin header is refused")
    func rejectsBrowsers() async throws {
        // Measured: the real client sends no Origin and every browser request
        // carries one, so this single rule blocks DNS rebinding outright while
        // allowing the intended client.
        try await withServer { client in
            for origin in [
                "http://evil.example.com",
                "https://localhost",
                "null",
            ] {
                let response = try await client.send(
                    #"{"method":"ping","jsonrpc":"2.0","id":1}"#,
                    origin: origin
                )
                #expect(response.status == 403, "\(origin) should be refused")
            }
        }
    }

    @Test("a GET is refused")
    func rejectsNonPost() async throws {
        try await withServer { client in
            let response = try await client.send("", method: "GET")
            #expect(response.status == 405)
        }
    }

    @Test("malformed JSON gets a parse error, not a dropped connection")
    func handlesMalformedJSON() async throws {
        try await withServer { client in
            let response = try await client.send("{ not json")

            #expect(response.status == 200)
            #expect(response.body.contains("-32700"))
            #expect(response.body.contains("null"), "a parse error answers with a null id")
        }
    }

    @Test("a notification is accepted and not answered")
    func acknowledgesNotifications() async throws {
        // Replying to a notification is a protocol violation.
        try await withServer { client in
            let response = try await client.send(
                #"{"method":"notifications/initialized","jsonrpc":"2.0"}"#
            )

            #expect(response.status == 202)
            #expect(response.body.isEmpty)
        }
    }

    @Test("the token is different on every start")
    func regeneratesTheToken() throws {
        // A token that outlives the process is a credential to steal.
        let first = MCPServer { _ in Data() }
        try first.start()
        let firstToken = first.token
        first.stop()

        let second = MCPServer { _ in Data() }
        try second.start()
        defer { second.stop() }

        #expect(!firstToken.isEmpty)
        #expect(second.token != firstToken)

        // Stopping must NOT leave an empty token. `Bearer \(token)` with an
        // empty token is literally `Bearer `, which anyone can send — and a
        // connection accepted just before the listener was cancelled can still
        // be in flight to read it.
        #expect(!first.token.isEmpty, "an empty token makes `Bearer ` valid")
        #expect(first.token.contains(" "),
                "the stopped token must be unmatchable by any single header value")
    }

    @Test("the endpoint is loopback")
    func bindsToLoopback() async throws {
        let server = MCPServer { _ in Data() }
        try server.start()
        defer { server.stop() }

        // The listener reports its port asynchronously, so the endpoint is nil
        // until it is ready.
        for _ in 0..<50 where server.port == nil {
            try await Task.sleep(for: .milliseconds(20))
        }
        let endpoint = try #require(server.endpoint)

        // Anything reachable off-host is the vulnerability.
        #expect(endpoint.hasPrefix("http://127.0.0.1:"))
    }
}
