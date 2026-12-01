import Foundation
import Testing
@testable import PyLadderAgent
@testable import PyLadderDocument

@MainActor
private final class W: AgentWorkspace { var agentDocuments: [TextDocument] = [] }

@Suite("Can an agent escape the open set?")
@MainActor
struct EscapeTests {
    private func decode(_ d: Data) throws -> (String, Bool) {
        let j = try JSONSerialization.jsonObject(with: d) as? [String: Any]
        let r = j?["result"] as? [String: Any]
        let c = r?["content"] as? [[String: Any]]
        return (c?.first?["text"] as? String ?? "", r?["isError"] as? Bool ?? false)
    }

    @Test("path traversal cannot reach a sibling file")
    func traversal() throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("escape-\(UUID().uuidString)").resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        try Data("open\n".utf8).write(to: dir.appendingPathComponent("open.py"))
        try Data("SECRET\n".utf8).write(to: dir.appendingPathComponent("secret.py"))

        let w = W()
        w.agentDocuments = [try TextDocument(contentsOf: dir.appendingPathComponent("open.py"))]
        let h = MCPToolHandler(workspace: w)

        for attack in [
            dir.appendingPathComponent("open.py").path + "/../secret.py",
            dir.path + "/./secret.py",
            "secret.py",
        ] {
            let (text, isError) = try decode(h.call(name: "read_file", arguments: ["path": attack], id: 1))
            #expect(isError, "traversal '\(attack)' must be refused, got: \(text.prefix(40))")
            #expect(!text.contains("SECRET"), "leaked via '\(attack)'")
        }
    }

    @Test("a symlink pointing outside the open set cannot be read")
    func symlinkEscape() throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("escape-\(UUID().uuidString)").resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let real = dir.appendingPathComponent("open.py")
        try Data("open\n".utf8).write(to: real)
        let secret = dir.appendingPathComponent("secret.py")
        try Data("SECRET\n".utf8).write(to: secret)
        let link = dir.appendingPathComponent("link.py")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: secret)

        let w = W()
        w.agentDocuments = [try TextDocument(contentsOf: real)]
        let h = MCPToolHandler(workspace: w)

        let (text, isError) = try decode(h.call(name: "read_file", arguments: ["path": link.path], id: 1))
        #expect(isError, "a symlink to a closed file must be refused")
        #expect(!text.contains("SECRET"))
    }

    @Test("an agent cannot edit a file it cannot read")
    func editEscape() throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("escape-\(UUID().uuidString)").resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        try Data("open\n".utf8).write(to: dir.appendingPathComponent("open.py"))
        let victim = dir.appendingPathComponent("victim.py")
        try Data("important = True\n".utf8).write(to: victim)

        let w = W()
        w.agentDocuments = [try TextDocument(contentsOf: dir.appendingPathComponent("open.py"))]
        let h = MCPToolHandler(workspace: w)

        _ = h.call(name: "edit_file", arguments: [
            "path": victim.path, "old_text": "important = True", "new_text": "important = False",
        ], id: 1)
        #expect(try String(contentsOf: victim, encoding: .utf8) == "important = True\n",
                "a closed file must be untouched")
    }
}

@Suite("A path names one file and no other")
@MainActor
struct PathRedirectTests {
    private func decode(_ d: Data) throws -> (String, Bool) {
        let j = try JSONSerialization.jsonObject(with: d) as? [String: Any]
        let r = j?["result"] as? [String: Any]
        let c = r?["content"] as? [[String: Any]]
        return (c?.first?["text"] as? String ?? "", r?["isError"] as? Bool ?? false)
    }

    @Test("an unopened path with a familiar basename does NOT hit the open file")
    func doesNotRedirectByBasename() throws {
        // The worst defect found in review: with prod/config.py open, an agent
        // asking to edit scratch/config.py was told "Edited config.py" and the
        // PRODUCTION file was rewritten. The reply named only the basename, so
        // it was indistinguishable from the edit the agent meant to make.
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("redirect-\(UUID().uuidString)").resolvingSymlinksInPath()
        let prod = dir.appendingPathComponent("prod")
        try FileManager.default.createDirectory(at: prod, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let openFile = prod.appendingPathComponent("config.py")
        try Data("SAFE = True\n".utf8).write(to: openFile)

        let w = W()
        w.agentDocuments = [try TextDocument(contentsOf: openFile)]
        let h = MCPToolHandler(workspace: w)

        // A path that names a directory the editor does not have open.
        let elsewhere = dir.appendingPathComponent("scratch/config.py").path
        let (_, isError) = try decode(h.call(name: "edit_file", arguments: [
            "path": elsewhere, "old_text": "SAFE = True", "new_text": "SAFE = False",
        ], id: 1))

        #expect(isError, "a path naming a directory must mean that file and no other")
        #expect(try String(contentsOf: openFile, encoding: .utf8) == "SAFE = True\n",
                "the open file must be untouched")
    }

    @Test("a bare filename still resolves, which is the whole point of the fallback")
    func bareFilenameStillWorks() throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("redirect-\(UUID().uuidString)").resolvingSymlinksInPath()
        try FileManager.default.createDirectory(
            at: dir.appendingPathComponent("src"), withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("src/only.py")
        try Data("x = 1\n".utf8).write(to: file)

        let w = W()
        w.agentDocuments = [try TextDocument(contentsOf: file)]
        let h = MCPToolHandler(workspace: w)

        let (_, isError) = try decode(h.call(name: "read_file", arguments: ["path": "only.py"], id: 1))
        #expect(!isError, "a model working from a listing sends the short form")
    }
}
