import Foundation
import Network

/// Serves MCP over loopback HTTP, so an agent can work on the live buffers.
///
/// **Security is the first requirement, not a later hardening pass.** This
/// exposes read and write access to the user's source code, and the exact
/// server shipped carelessly before: CVE-2025-49596 gave remote code execution
/// through an unauthenticated localhost MCP endpoint plus DNS rebinding, rated
/// CVSS 9.4. Three defences, all of them mandatory:
///
/// 1. **Loopback only.** The listener refuses to bind anywhere else.
/// 2. **A bearer token**, generated per launch and never persisted.
/// 3. **Any `Origin` header is rejected.** Measured: the real client sends
///    none, and every browser request carries one — so this single rule blocks
///    the rebinding attack outright while allowing the intended client.
///
/// And it is **off by default**. A server nobody switched on cannot be
/// attacked.
public final class MCPServer: @unchecked Sendable {

    /// Handles one parsed request and returns the response body.
    public typealias Handler = @Sendable (MCPProtocol.Request) async -> Data

    public private(set) var port: UInt16?
    /// Generated fresh on each start. Not written to disk: a token that
    /// outlives the process is a credential to steal.
    public private(set) var token: String = ""

    private var listener: NWListener?
    private let handler: Handler
    private let queue = DispatchQueue(label: "pyladder.mcp")

    public init(handler: @escaping Handler) {
        self.handler = handler
    }

    public var isRunning: Bool { listener != nil }

    // MARK: Lifecycle

    public func start(preferredPort: UInt16 = 0) throws {
        guard listener == nil else { return }

        token = Self.makeToken()

        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        // Loopback only. A server reachable off-host is the CVE.
        parameters.requiredLocalEndpoint = .hostPort(host: "127.0.0.1", port: 0)

        let listener = try NWListener(
            using: parameters,
            on: preferredPort == 0 ? .any : NWEndpoint.Port(rawValue: preferredPort)!
        )
        listener.newConnectionHandler = { [weak self] connection in
            self?.accept(connection)
        }
        listener.stateUpdateHandler = { [weak self] state in
            if case .ready = state { self?.port = listener.port?.rawValue }
        }
        listener.start(queue: queue)
        self.listener = listener
    }

    public func stop() {
        listener?.cancel()
        listener = nil
        port = nil
        // Deliberately NOT cleared to "". An empty token makes the required
        // header literally `Bearer `, which anyone can send — and a connection
        // accepted just before the listener was cancelled can still be in
        // flight and observe it. Replaced with a value nothing can produce
        // instead, so a stopped server refuses everything.
        token = Self.unusableToken
    }

    /// A token no client can present. Contains a space, so `Bearer \(token)`
    /// cannot be matched by any single header value a client would send.
    private static let unusableToken = "stopped stopped"

    /// What to paste into `claude mcp add`.
    public var endpoint: String? {
        port.map { "http://127.0.0.1:\($0)/mcp" }
    }

    private static func makeToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        return bytes.map { String(format: "%02x", $0) }.joined()
    }

    // MARK: Connections

    private func accept(_ connection: NWConnection) {
        connection.start(queue: queue)
        receive(on: connection, buffer: Data())
    }

    private func receive(on connection: NWConnection, buffer: Data) {
        connection.receive(
            minimumIncompleteLength: 1, maximumLength: 65_536
        ) { [weak self] data, _, isComplete, error in
            guard let self else { return }
            var buffer = buffer
            if let data { buffer.append(data) }

            if error != nil {
                connection.cancel()
                return
            }

            // Wait for the full body before answering; a POST can arrive split
            // across several reads.
            if let request = HTTPRequest(buffer) {
                Task { await self.respond(to: request, on: connection) }
                return
            }
            if isComplete {
                connection.cancel()
                return
            }
            // Bound the wait. A client that announces a huge Content-Length and
            // then dribbles bytes — or never sends the blank line at all —
            // would otherwise grow this buffer until the app is killed, and it
            // could do so without ever authenticating.
            guard buffer.count <= HTTPRequest.maximumBodyBytes
                + HTTPRequest.maximumHeaderBytes else {
                connection.cancel()
                return
            }
            self.receive(on: connection, buffer: buffer)
        }
    }

    private func respond(to request: HTTPRequest, on connection: NWConnection) async {
        // An Origin header means a browser is calling, and a browser has no
        // business here. This is the rebinding defence.
        if request.headers["origin"] != nil {
            send(status: "403 Forbidden", body: Data(), on: connection)
            return
        }
        guard request.headers["authorization"] == "Bearer \(token)" else {
            send(status: "401 Unauthorized", body: Data(), on: connection)
            return
        }
        guard request.method == "POST" else {
            send(status: "405 Method Not Allowed", body: Data(), on: connection)
            return
        }

        let parsed: MCPProtocol.Request
        do {
            parsed = try MCPProtocol.parse(request.body)
        } catch {
            send(
                status: "200 OK",
                body: MCPProtocol.error(
                    code: MCPProtocol.Code.parseError,
                    message: "\(error)",
                    id: nil
                ),
                on: connection
            )
            return
        }

        // A notification is acknowledged at the transport level and never
        // answered in JSON-RPC.
        if parsed.isNotification {
            send(status: "202 Accepted", body: Data(), on: connection)
            return
        }

        let body = await handler(parsed)
        send(status: "200 OK", body: body, on: connection)
    }

    private func send(status: String, body: Data, on connection: NWConnection) {
        // `Connection: close` on every response: MCP permits answering each
        // POST with a plain JSON body, so there is no keep-alive, no chunked
        // encoding, and no SSE framing to implement.
        var response = Data("""
            HTTP/1.1 \(status)\r\n\
            Content-Type: application/json\r\n\
            Content-Length: \(body.count)\r\n\
            Connection: close\r\n\r\n
            """.utf8)
        response.append(body)

        connection.send(content: response, completion: .contentProcessed { _ in
            connection.cancel()
        })
    }
}

// MARK: - A minimal HTTP request

/// Just enough HTTP to read one POST.
///
/// Returns `nil` until the whole body has arrived, which is how the read loop
/// knows to keep waiting.
struct HTTPRequest {
    let method: String
    let path: String
    let headers: [String: String]
    let body: Data

    init?(_ data: Data) {
        let separator = Data("\r\n\r\n".utf8)
        guard let headerEnd = data.range(of: separator) else { return nil }

        let headerText = String(decoding: data[..<headerEnd.lowerBound], as: UTF8.self)
        var lines = headerText.components(separatedBy: "\r\n")
        guard !lines.isEmpty else { return nil }

        let requestLine = lines.removeFirst().components(separatedBy: " ")
        guard requestLine.count >= 2 else { return nil }
        method = requestLine[0]
        path = requestLine[1]

        var parsed: [String: String] = [:]
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { continue }
            // Lower-cased: HTTP header names are case-insensitive and clients
            // do not agree on capitalization.
            let name = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
            let value = line[line.index(after: colon)...]
                .trimmingCharacters(in: .whitespaces)
            parsed[name] = value
        }
        headers = parsed

        let bodyStart = headerEnd.upperBound
        // A negative Content-Length made `available >= expected` pass and then
        // built a backwards range: `Range requires lowerBound <= upperBound`,
        // a trap. This runs before the Origin and token checks, so any process
        // able to reach the port could kill the editor — and every unsaved
        // buffer with it — by sending eight bytes.
        guard let expected = Int(parsed["content-length"] ?? "0"),
              expected >= 0,
              expected <= HTTPRequest.maximumBodyBytes else { return nil }

        let available = data.count - bodyStart
        guard available >= expected else { return nil }   // keep reading

        body = data.subdata(in: bodyStart..<(bodyStart + expected))
    }

    /// Largest body worth accepting. MCP messages are small; anything larger is
    /// a mistake or an attempt to exhaust memory.
    static let maximumBodyBytes = 8 * 1_024 * 1_024
    /// Largest header section. Without a cap, a client that never sends the
    /// blank line grows the read buffer until the app is killed.
    static let maximumHeaderBytes = 64 * 1_024
}
