import Foundation
import Testing
@testable import PyLadderAgent

@Suite("The HTTP parser cannot be made to misbehave")
struct HTTPParserTests {
    @Test("a partial request returns nil rather than parsing garbage")
    func waitsForTheWholeBody() {
        // The read loop relies on nil meaning "keep waiting". Parsing early
        // would answer a request that has not arrived.
        let partial = "POST /mcp HTTP/1.1\r\nContent-Length: 100\r\n\r\n{\"a\":"
        #expect(HTTPRequest(Data(partial.utf8)) == nil)
    }

    @Test("headers without a terminator return nil")
    func incompleteHeaders() {
        #expect(HTTPRequest(Data("POST /mcp HTTP/1.1\r\nAuthorization: Bear".utf8)) == nil)
    }

    @Test("malformed input does not trap")
    func survivesGarbage() {
        // Nothing here should crash — the worst legitimate outcome is nil.
        let attacks = [
            "",
            "\r\n\r\n",
            "GARBAGE\r\n\r\n",
            "POST\r\n\r\n",                                   // no path
            "POST /mcp HTTP/1.1\r\nContent-Length: -5\r\n\r\n",  // negative length
            "POST /mcp HTTP/1.1\r\nContent-Length: 999999999\r\n\r\nx",
            "POST /mcp HTTP/1.1\r\nContent-Length: abc\r\n\r\n",
            "POST /mcp HTTP/1.1\r\n:novalue\r\n\r\n",
            "POST /mcp HTTP/1.1\r\nNoColonHeader\r\n\r\n",
            String(repeating: "A", count: 100_000) + "\r\n\r\n",
        ]
        for attack in attacks {
            _ = HTTPRequest(Data(attack.utf8))   // must not trap
        }
        #expect(Bool(true), "no input caused a trap")
    }

    @Test("header names are matched case-insensitively")
    func headersAreCaseInsensitive() {
        // Clients disagree on capitalization, and the auth check depends on
        // finding the header at all.
        let request = HTTPRequest(Data("""
            POST /mcp HTTP/1.1\r
            AUTHORIZATION: Bearer abc\r
            OrIgIn: http://evil.com\r
            Content-Length: 2\r
            \r
            {}
            """.utf8))

        #expect(request?.headers["authorization"] == "Bearer abc")
        #expect(request?.headers["origin"] == "http://evil.com",
                "a mixed-case Origin must still be caught")
    }

    @Test("a body longer than Content-Length is truncated to it")
    func respectsContentLength() {
        // Otherwise a request could smuggle a second one after it.
        let request = HTTPRequest(Data("""
            POST /mcp HTTP/1.1\r
            Content-Length: 2\r
            \r
            {}EXTRA
            """.utf8))

        #expect(request?.body.count == 2)
        #expect(String(decoding: request?.body ?? Data(), as: UTF8.self) == "{}")
    }
}

@Suite("Bodies are bounded")
struct HTTPBodyLimitTests {
    @Test("a negative Content-Length is refused, not trapped")
    func negativeContentLength() {
        // This trapped before the fix — and it runs BEFORE the Origin and token
        // checks, so any process able to reach the port could kill the editor,
        // and every unsaved buffer with it, by sending eight bytes.
        #expect(HTTPRequest(Data("POST /mcp HTTP/1.1\r\nContent-Length: -5\r\n\r\nxxxx".utf8)) == nil)
    }

    @Test("an absurd Content-Length is refused rather than waited on")
    func absurdContentLength() {
        // Announcing a huge body and then dribbling bytes grew the read buffer
        // without bound, unauthenticated.
        let request = HTTPRequest(Data(
            "POST /mcp HTTP/1.1\r\nContent-Length: 999999999999\r\n\r\nx".utf8
        ))
        #expect(request == nil)
    }

    @Test("a non-numeric Content-Length is refused")
    func nonNumericContentLength() {
        #expect(HTTPRequest(Data("POST /mcp HTTP/1.1\r\nContent-Length: abc\r\n\r\n".utf8)) == nil)
    }

    @Test("a body at the limit is still accepted")
    func acceptsLargeButLegalBodies() {
        let size = 1_024
        let body = String(repeating: "x", count: size)
        let request = HTTPRequest(Data(
            "POST /mcp HTTP/1.1\r\nContent-Length: \(size)\r\n\r\n\(body)".utf8
        ))
        #expect(request?.body.count == size)
    }
}
