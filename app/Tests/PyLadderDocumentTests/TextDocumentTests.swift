import Foundation
import Testing
@testable import PyLadderDocument

/// A real directory on the real filesystem, cleaned up after each test.
///
/// These invariants are about actual file-system behaviour — atomic replace,
/// inode changes, external writes — so they are tested against real files. A
/// mock would only prove the mock agrees with itself.
private struct TemporaryDirectory {
    let url: URL

    init() {
        url = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-doc-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    }

    func file(_ name: String, containing contents: String = "") -> URL {
        let target = url.appendingPathComponent(name)
        try? Data(contents.utf8).write(to: target)
        return target
    }

    func bytes(of url: URL) -> Data { (try? Data(contentsOf: url)) ?? Data() }

    /// Simulate another program writing the file (a git checkout, a formatter).
    func externallyWrite(_ url: URL, _ contents: String) {
        try? Data(contents.utf8).write(to: url)
    }

    func cleanUp() { try? FileManager.default.removeItem(at: url) }
}

@Suite("TextDocument — save is atomic and byte-faithful (N1, N2)")
@MainActor
struct TextDocumentSaveTests {

    @Test("an unedited save leaves the file byte-identical")
    func unchangedSaveIsByteIdentical() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        // CRLF with no trailing newline: the combination Swift's String would
        // silently destroy.
        let file = directory.url.appendingPathComponent("main.py")
        let original = Data("a = 1\r\nb = 2".utf8)
        try original.write(to: file)

        let document = try TextDocument(contentsOf: file)
        _ = try document.save(force: true)

        #expect(directory.bytes(of: file) == original)
    }

    @Test("an edit is written with the file's own line-ending convention")
    func editKeepsLineEndingConvention() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.url.appendingPathComponent("main.py")
        try Data("a = 1\r\n".utf8).write(to: file)

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: document.text + "b = 2\n")
        _ = try document.save()

        #expect(directory.bytes(of: file) == Data("a = 1\r\nb = 2\r\n".utf8))
    }

    @Test("saving a clean document is a no-op")
    func cleanSaveDoesNothing() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "a = 1\n")

        let document = try TextDocument(contentsOf: file)
        #expect(try document.save() == .unchanged)
    }

    @Test("a new file is created on first save")
    func createsNewFile() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.url.appendingPathComponent("new.py")

        let document = TextDocument(newFileAt: file)
        document.recordHumanEdit(text: "print('hi')\n")
        #expect(try document.save() == .saved)
        #expect(directory.bytes(of: file) == Data("print('hi')\n".utf8))
    }

    @Test("saving into a missing parent directory fails loudly, never silently")
    func missingParentIsAnError() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.url.appendingPathComponent("gone/main.py")

        let document = TextDocument(newFileAt: file)
        document.recordHumanEdit(text: "x = 1\n")

        // A silent failure here is the worst outcome the design can produce:
        // the user keeps typing and nothing reaches disk.
        #expect(throws: TextDocument.SaveError.parentDirectoryMissing) {
            _ = try document.save()
        }
    }

    @Test("a path that became a directory is refused")
    func pathBecameDirectoryIsAnError() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "a = 1\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "a = 2\n")

        try FileManager.default.removeItem(at: file)
        try FileManager.default.createDirectory(at: file, withIntermediateDirectories: true)

        #expect(throws: TextDocument.SaveError.pathIsDirectory) {
            _ = try document.save()
        }
    }

    @Test("saving through a symlink preserves the link and updates its target")
    func symlinkSurvivesAtomicReplace() throws {
        // Symlinked source is common in dotfile repos and .venv layouts, and
        // both obvious implementations get it wrong: `replaceItemAt` on the
        // link path THROWS (the save silently fails), and `Data.write(.atomic)`
        // DESTROYS the link, leaving a regular file where the user had a link.
        // Resolving the path first is what makes this pass.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let real = directory.file("real.py", containing: "original\n")
        let link = directory.url.appendingPathComponent("link.py")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)

        let document = try TextDocument(contentsOf: link)
        document.recordHumanEdit(text: "updated\n")
        #expect(try document.save() == .saved)

        let stillASymlink = (try? FileManager.default
            .destinationOfSymbolicLink(atPath: link.path)) != nil
        #expect(stillASymlink, "the symlink must survive, not be replaced by a regular file")
        #expect(directory.bytes(of: real) == Data("updated\n".utf8),
                "the write must land in the link's target")
    }

    @Test("the staging temp file never appears inside the project directory")
    func stagingDoesNotPolluteTheProject() throws {
        // The temp file must not land next to the real one: it would fire
        // file-tree events, flicker into the sidebar, and be picked up by
        // anything scanning the project. `.itemReplacementDirectory` also
        // guarantees same-volume placement, without which the replace fails
        // outright with EXDEV rather than falling back to a copy.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "a = 1\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "a = 2\n")
        _ = try document.save()

        let siblings = try FileManager.default
            .contentsOfDirectory(atPath: directory.url.path)
        #expect(siblings == ["main.py"],
                "the project directory must contain only the file itself, found: \(siblings)")
    }

    @Test("permissions survive a save")
    func permissionsArePreserved() throws {
        // replaceItemAt is the only replace primitive that preserves both mode
        // and extended attributes; raw rename(2) silently drops to the temp
        // file's 0644. An executable script must stay executable.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("script.py", containing: "#!/usr/bin/env python3\n")
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: file.path)

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "#!/usr/bin/env python3\nprint('hi')\n")
        _ = try document.save()

        let mode = try FileManager.default
            .attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber
        #expect(mode?.intValue == 0o755, "an executable script must stay executable")
    }

    @Test("editing a symlinked file repeatedly keeps writing through the link")
    func symlinkSurvivesRepeatedSaves() throws {
        // The first save is the easy case. An atomic replace changes the inode,
        // so this checks the link is not degraded by the second one either.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let real = directory.file("real.py", containing: "v0\n")
        let link = directory.url.appendingPathComponent("link.py")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)

        let document = try TextDocument(contentsOf: link)
        for version in 1...3 {
            document.recordHumanEdit(text: "v\(version)\n")
            #expect(try document.save() == .saved)
        }

        let stillASymlink = (try? FileManager.default
            .destinationOfSymbolicLink(atPath: link.path)) != nil
        #expect(stillASymlink)
        #expect(directory.bytes(of: real) == Data("v3\n".utf8))
    }
}

@Suite("TextDocument — external changes are never silently resolved (N3, N4)")
@MainActor
struct TextDocumentConflictTests {

    @Test("a save refuses to clobber an external change")
    func saveRefusesToClobber() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "mine\n")

        // Another tool rewrites the file — a git checkout, a formatter.
        directory.externallyWrite(file, "theirs\n")

        #expect(try document.save() == .conflict)
        #expect(directory.bytes(of: file) == Data("theirs\n".utf8),
                "their content must survive an unforced save")
    }

    @Test("an explicit overwrite is honoured")
    func forcedSaveOverwrites() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "mine\n")
        directory.externallyWrite(file, "theirs\n")

        #expect(try document.save(force: true) == .saved)
        #expect(directory.bytes(of: file) == Data("mine\n".utf8))
    }

    @Test("our own save does not look like an external change")
    func ownWriteIsNotAConflict() throws {
        // The false-conflict bug: a watcher event fires for our own write and
        // the user is asked to resolve a conflict with themselves.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "a = 1\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "a = 2\n")
        _ = try document.save()

        #expect(try document.compareWithDisk() == .unchanged)
    }

    @Test("a clean buffer reports an external change as safe to reload")
    func cleanBufferCanReload() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        directory.externallyWrite(file, "theirs\n")

        #expect(try document.compareWithDisk() == .changedWhileClean)
        try document.reloadFromDisk()
        #expect(document.text == "theirs\n")
        #expect(!document.isDirty)
    }

    @Test("a dirty buffer reports a conflict rather than reloading")
    func dirtyBufferConflicts() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "mine\n")
        directory.externallyWrite(file, "theirs\n")

        #expect(try document.compareWithDisk() == .conflict)
        #expect(document.text == "mine\n", "the buffer must not be replaced")
    }

    @Test("an external write matching our buffer is convergence, not a conflict")
    func identicalContentIsNotAConflict() throws {
        // Content identity earns this for free: there is nothing to choose
        // between when both sides already agree.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "same\n")
        directory.externallyWrite(file, "same\n")

        #expect(try document.compareWithDisk() == .unchanged)
    }

    @Test("a deleted file keeps its buffer and can be recreated by saving")
    func deletionKeepsTheBuffer() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")

        let document = try TextDocument(contentsOf: file)
        document.recordHumanEdit(text: "unsaved work\n")
        try FileManager.default.removeItem(at: file)

        #expect(try document.compareWithDisk() == .deleted)
        #expect(document.text == "unsaved work\n")

        _ = try document.save()
        #expect(directory.bytes(of: file) == Data("unsaved work\n".utf8))
    }
}

@Suite("TextDocument — one writer at a time (N7, N8, N16)")
@MainActor
struct TextDocumentConcurrencyTests {

    private func document(_ directory: TemporaryDirectory) throws -> TextDocument {
        try TextDocument(contentsOf: directory.file("main.py", containing: "abcdef\n"))
    }

    @Test("revision increases on every mutation, from either writer")
    func revisionIsMonotonic() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)

        #expect(document.revision == 0)
        document.recordHumanEdit(text: "x\n")
        #expect(document.revision == 1)

        _ = document.acquireLock(for: .agent(label: "Claude"))
        _ = document.apply(
            .init(anchor: "x", replacement: "y"),
            as: .agent(label: "Claude")
        )
        #expect(document.revision == 2)
    }

    @Test("an edit still applies after surrounding text shifted")
    func anchorSurvivesTextShiftingAround() throws {
        // The case that motivates anchoring over offsets: an agent reads the
        // document, spends seconds deciding, and by the time its edit arrives
        // every offset it computed has moved. The edit is still perfectly
        // applicable, and rejecting it would be needless brittleness.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "def target():\n    pass\n")
        let document = try TextDocument(contentsOf: file)

        // Agent reads here and computes a range against THIS text.
        let snapshot = document.text
        let anchorRange = snapshot.range(of: "pass")!

        // Meanwhile a human inserts lines ABOVE, moving everything down.
        document.recordHumanEdit(text: "import os\nimport sys\n" + snapshot)

        _ = document.acquireLock(for: .agent(label: "Claude"))
        let outcome = document.apply(
            .init(anchor: "pass", replacement: "return 42", expectedRange: anchorRange),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .applied(revision: 2))
        #expect(document.text.contains("return 42"))
        #expect(document.text.contains("import os"), "the human's edit must survive")
    }

    @Test("an ambiguous anchor is refused rather than guessed")
    func ambiguousAnchorIsRefused() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "x = 1\ny = 1\nx = 1\n")
        let document = try TextDocument(contentsOf: file)
        _ = document.acquireLock(for: .agent(label: "Claude"))

        // "x = 1" occurs twice. Picking one would be a coin flip on the user's
        // source code, so the agent is asked for more context instead.
        let outcome = document.apply(
            .init(anchor: "x = 1", replacement: "x = 2"),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .anchorAmbiguous(occurrences: 2))
        #expect(document.text == "x = 1\ny = 1\nx = 1\n", "nothing may change")
    }

    @Test("an anchor whose text is gone is refused")
    func missingAnchorIsRefused() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)
        _ = document.acquireLock(for: .agent(label: "Claude"))

        // Genuine semantic staleness: what the agent meant to change no longer
        // exists. This is the case that SHOULD reject — unlike a moved offset.
        let outcome = document.apply(
            .init(anchor: "no_such_text", replacement: "x"),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .anchorNotFound)
        #expect(document.text == "abcdef\n")
    }

    @Test("a writer without the lock cannot edit")
    func lockExcludesOtherWriters() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)

        #expect(document.acquireLock(for: .agent(label: "Claude")))
        #expect(document.lockedBy == .agent(label: "Claude"))

        // While an agent holds the lock the human is read-only — one writer at
        // a time, so the two never interleave mid-edit.
        let outcome = document.apply(
            .init(anchor: "abc", replacement: "typed"),
            as: .human
        )
        #expect(outcome == .locked(by: .agent(label: "Claude")))

        document.releaseLock()
        #expect(document.lockedBy == .human)
    }

    @Test("a second agent cannot take a held lock")
    func lockIsExclusive() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)

        #expect(document.acquireLock(for: .agent(label: "first")))
        #expect(!document.acquireLock(for: .agent(label: "second")))
        #expect(document.lockedBy == .agent(label: "first"))
    }

    @Test("an agent edit flags the document so Run can warn once")
    func agentEditsAreFlagged() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)

        #expect(!document.agentTouched)
        _ = document.acquireLock(for: .agent(label: "Claude"))
        _ = document.apply(
            .init(anchor: "abc", replacement: "# added"),
            as: .agent(label: "Claude")
        )

        // Run asks once before executing code the human has not read.
        #expect(document.agentTouched)
        document.acknowledgeAgentEdits()
        #expect(!document.agentTouched)
    }

    @Test("a valid agent edit is applied and reports the new revision")
    func validEditApplies() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)
        _ = document.acquireLock(for: .agent(label: "Claude"))

        let outcome = document.apply(
            .init(anchor: "abc", replacement: "XYZ"),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .applied(revision: 1))
        #expect(document.text == "XYZdef\n")
        #expect(document.isDirty)
    }

    @Test("the position hint is used when it still holds, avoiding a scan")
    func hintFastPathApplies() throws {
        // The common case: nothing moved, so the edit lands without searching
        // the document at all.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let document = try document(directory)
        _ = document.acquireLock(for: .agent(label: "Claude"))

        let hint = document.text.range(of: "abc")!
        let outcome = document.apply(
            .init(anchor: "abc", replacement: "XYZ", expectedRange: hint),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .applied(revision: 1))
        #expect(document.text == "XYZdef\n")
    }

    @Test("a stale hint falls back to the anchor instead of corrupting text")
    func staleHintDoesNotMisapply() throws {
        // A hint pointing at the wrong place must never be trusted — applying
        // there would silently corrupt the file, which is the exact failure
        // that position-addressed edits invite.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "aaa\nbbb\nccc\n")
        let document = try TextDocument(contentsOf: file)
        _ = document.acquireLock(for: .agent(label: "Claude"))

        let wrongHint = document.text.range(of: "aaa")!
        let outcome = document.apply(
            .init(anchor: "ccc", replacement: "zzz", expectedRange: wrongHint),
            as: .agent(label: "Claude")
        )

        #expect(outcome == .applied(revision: 1))
        #expect(document.text == "aaa\nbbb\nzzz\n", "the anchor wins over the bad hint")
    }
}

@Suite("A reload cannot land under an agent's edit")
@MainActor
struct ReloadLockTests {

    @Test("reloading is refused while an agent holds the lock")
    func refusesReloadUnderAgent() throws {
        // Latent rather than live — every caller today reloads only a clean
        // buffer — but a reload landing mid-edit would replace the very text
        // the agent is working on, which is the interleaving the lock exists
        // to prevent.
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")
        let document = try TextDocument(contentsOf: file)

        #expect(document.acquireLock(for: .agent(label: "Claude")))
        directory.externallyWrite(file, "theirs\n")

        #expect(throws: TextDocument.ReloadError.lockedByAgent) {
            try document.reloadFromDisk()
        }
        #expect(document.text == "original\n", "the agent's view must not move")
    }

    @Test("reloading works once the lock is released")
    func allowsReloadAfterRelease() throws {
        let directory = TemporaryDirectory()
        defer { directory.cleanUp() }
        let file = directory.file("main.py", containing: "original\n")
        let document = try TextDocument(contentsOf: file)

        _ = document.acquireLock(for: .agent(label: "Claude"))
        document.releaseLock()
        directory.externallyWrite(file, "theirs\n")

        try document.reloadFromDisk()
        #expect(document.text == "theirs\n")
    }
}
