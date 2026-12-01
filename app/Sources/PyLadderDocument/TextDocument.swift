import Foundation
import Observation

/// One file, owned end to end: its text, its dirty state, its identity on disk,
/// and every decision about reconciling the two.
///
/// This is deliberately one deep type rather than a set of collaborating ones.
/// An earlier design split it into `TextDocument` / `DocumentStore` /
/// `FileWatcher` / `EditJournal`; that was a temporal decomposition — "detect a
/// change" is a *step in this type's lifecycle*, not a peer of "hold the
/// content" — and it leaked the definition of file identity into three places.
/// Callers here ask to open, save, or reload; how change is detected and what
/// counts as "the same file" stays inside.
///
/// **Isolation.** `@MainActor`, not an `actor`. The text is mirrored by an
/// `NSTextStorage`, which is main-actor-only; an actor holding its own copy
/// would be two states with an `await` between them, and a keystroke landing in
/// that gap would diverge them permanently.
///
/// **Observable**, because the UI depends on it. Without this, SwiftUI
/// registers no dependency on `revision` or `isDirty`: an agent editing over
/// MCP changes the document and nothing re-renders, so the screen keeps showing
/// stale text and the unsaved dot never appears until some unrelated event
/// happens to invalidate the view. That is precisely the quiet case — an agent
/// working while the user sits still — where it matters most.
@MainActor
@Observable
public final class TextDocument {

    // MARK: - Identity

    public let url: URL

    /// The text as the editor sees it: canonical `\n` line endings, no BOM.
    /// ``FileTextProfile`` restores the file's own conventions on save.
    public private(set) var text: String

    /// Increments on **every** mutation, from any writer.
    ///
    /// Agent edits carry the revision they were computed against and are
    /// rejected if it has moved (N7). That only means anything if human typing
    /// bumps it too — otherwise an agent's ranges are computed against text the
    /// human has already changed, and land in the wrong place.
    public private(set) var revision: Int = 0

    /// Text differs from what is on disk.
    public var isDirty: Bool { text != savedText }

    /// The text as of the last successful load or save — the baseline `isDirty`
    /// compares against.
    private var savedText: String

    /// How to turn ``text`` back into bytes that match the original file.
    private var profile: FileTextProfile

    /// What we last knew to be on disk. `nil` for a file never written.
    private var lastKnownIdentity: DiskIdentity?

    // MARK: - Writers

    /// Who currently holds the exclusive right to mutate this document.
    ///
    /// Ranges are not a safe address space for two concurrent writers: an agent
    /// edit computed against revision 7 cannot be applied to a document the
    /// human is still typing into without either corrupting the text or
    /// silently moving their caret. Rather than reconcile (operational
    /// transform), this serializes — one writer at a time (N16).
    public enum Writer: Equatable, Sendable {
        case human
        /// Held by an agent. The editor is read-only and says so.
        case agent(label: String)
    }

    public private(set) var lockedBy: Writer = .human

    /// An agent has edited since the human last ran this file. Run asks for
    /// confirmation once, so code the human never read is not executed silently.
    public private(set) var agentTouched: Bool = false

    // MARK: - Opening

    /// Load a file from disk.
    ///
    /// Throws rather than guessing when the bytes are not valid UTF-8: choosing
    /// an encoding on the user's behalf would corrupt the file on the next save.
    public init(contentsOf url: URL) throws {
        let data = try Data(contentsOf: url)
        let (text, profile) = try FileTextProfile.decode(data)
        self.url = url
        self.text = text
        self.savedText = text
        self.profile = profile
        self.lastKnownIdentity = try DiskIdentity.read(at: url)
    }

    /// A document for a file that does not exist yet.
    public init(newFileAt url: URL) {
        self.url = url
        self.text = ""
        self.savedText = ""
        self.profile = .newFile
        self.lastKnownIdentity = nil
    }

    // MARK: - Editing

    /// Result of an attempted agent edit.
    public enum EditOutcome: Equatable, Sendable {
        case applied(revision: Int)
        /// The text the agent meant to replace is no longer present. It must
        /// re-read; nothing is guessed and nothing is applied (N7).
        case anchorNotFound
        /// The anchor appears more than once, so which occurrence was meant is
        /// genuinely unknown. The agent must send more surrounding context.
        case anchorAmbiguous(occurrences: Int)
        /// Another writer holds the lock.
        case locked(by: Writer)
        /// The range does not lie within the current text.
        case invalidRange
    }

    /// An edit addressed by the text it expects to replace, not by position.
    ///
    /// Position is the wrong address space for an edit computed against a
    /// snapshot: an agent reads the document, thinks for several seconds while
    /// the human keeps typing, and every offset it computed has since moved. A
    /// revision number does not fix that — it only detects it, and detection
    /// means rejecting edits that would have been perfectly applicable.
    ///
    /// So the anchor is the authority and the range is a hint. If the anchor
    /// still occurs exactly once, the edit is unambiguous no matter how much
    /// text shifted around it, and it applies. Only genuine ambiguity — the
    /// anchor missing, or occurring several times — is refused.
    public struct AnchoredEdit: Equatable, Sendable {
        /// The exact text being replaced. Must be unique in the document.
        public let anchor: String
        public let replacement: String
        /// Where the anchor was when the agent read it. Searched first, so the
        /// common case costs no scan; never trusted on its own.
        public let expectedRange: Range<String.Index>?

        public init(
            anchor: String,
            replacement: String,
            expectedRange: Range<String.Index>? = nil
        ) {
            self.anchor = anchor
            self.replacement = replacement
            self.expectedRange = expectedRange
        }
    }

    /// Apply an edit located by its anchor text.
    ///
    /// Deliberately has no `await` between locating the anchor and committing
    /// the change: a suspension there would let the human type in between and
    /// make the check decorative.
    @discardableResult
    public func apply(_ edit: AnchoredEdit, as writer: Writer) -> EditOutcome {
        guard writer == lockedBy else { return .locked(by: lockedBy) }
        guard !edit.anchor.isEmpty else { return .anchorNotFound }

        // Fast path: the hint still holds, so no scan is needed at all.
        if let hint = edit.expectedRange,
           hint.lowerBound >= text.startIndex, hint.upperBound <= text.endIndex,
           text[hint] == edit.anchor {
            text.replaceSubrange(hint, with: edit.replacement)
            revision += 1
            if case .agent = writer { agentTouched = true }
            return .applied(revision: revision)
        }

        // The hint moved. That is routine, not an error — find the anchor.
        var matches: [Range<String.Index>] = []
        var searchStart = text.startIndex
        while let found = text.range(of: edit.anchor, range: searchStart..<text.endIndex) {
            matches.append(found)
            if matches.count > 1 { break }  // Ambiguity is decided by two.
            searchStart = found.upperBound
        }

        guard let target = matches.first else { return .anchorNotFound }
        guard matches.count == 1 else { return .anchorAmbiguous(occurrences: matches.count) }

        text.replaceSubrange(target, with: edit.replacement)
        revision += 1
        if case .agent = writer { agentTouched = true }
        return .applied(revision: revision)
    }

    /// Replace an exact range, for a caller that genuinely knows the position —
    /// a UI action on the current text, not an agent working from a snapshot.
    ///
    /// Agents should use ``apply(_:as:)`` instead: an offset computed against a
    /// snapshot is stale the moment anyone types, and this method has no way to
    /// tell a still-correct offset from a moved one.
    @discardableResult
    public func replace(
        range: Range<String.Index>,
        with replacement: String,
        as writer: Writer
    ) -> EditOutcome {
        guard writer == lockedBy else { return .locked(by: lockedBy) }
        guard range.lowerBound >= text.startIndex, range.upperBound <= text.endIndex else {
            return .invalidRange
        }

        text.replaceSubrange(range, with: replacement)
        revision += 1
        if case .agent = writer { agentTouched = true }
        return .applied(revision: revision)
    }

    /// Record text the human typed. The editor's text view is the source of
    /// truth for their edits; this observes the result rather than driving it.
    public func recordHumanEdit(text newText: String) {
        guard newText != text else { return }
        text = newText
        revision += 1
    }

    /// Take the exclusive write lock for an agent. Fails if a lock is held.
    public func acquireLock(for writer: Writer) -> Bool {
        guard lockedBy == .human, writer != .human else { return false }
        lockedBy = writer
        return true
    }

    public func releaseLock() {
        lockedBy = .human
    }

    /// The human has seen the current state; a Run need not warn about it.
    public func acknowledgeAgentEdits() {
        agentTouched = false
    }

    // MARK: - Saving

    public enum SaveOutcome: Equatable, Sendable {
        case saved
        /// Nothing to write.
        case unchanged
        /// The file changed underneath us. Not written — the caller must decide
        /// (N3). Never resolved silently.
        case conflict
    }

    /// Why a reload was refused.
    public enum ReloadError: Error, Equatable {
        /// An agent is mid-edit; replacing the text underneath it is the
        /// interleaving the exclusive lock exists to prevent.
        case lockedByAgent
    }

    /// Why a save could not be attempted at all.
    ///
    /// These are surfaced as persistent, visible states rather than logged: a
    /// debounced save that fails quietly means the user types for ten minutes
    /// with nothing reaching disk.
    public enum SaveError: Error, Equatable {
        /// The path is now a directory.
        case pathIsDirectory
        /// The parent directory no longer exists (branch switch, rename).
        case parentDirectoryMissing
        /// Permissions, a full disk, an unmounted volume.
        case writeFailed(String)
    }

    /// Write the buffer to disk atomically.
    ///
    /// The write goes to a temporary file in the *same directory* and is then
    /// swapped in, so the file on disk is only ever the old bytes or the new
    /// ones — never a half-written hybrid (N1). Line endings, trailing newline,
    /// and BOM are restored from the profile, so an unedited save is
    /// byte-identical (N2).
    ///
    /// - Parameter force: proceed even if the file changed on disk. Only ever
    ///   set after a human has explicitly chosen to overwrite.
    @discardableResult
    public func save(force: Bool = false) throws -> SaveOutcome {
        guard isDirty || force else { return .unchanged }

        let parent = url.resolvingSymlinksInPath().deletingLastPathComponent()
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: parent.path, isDirectory: &isDirectory),
              isDirectory.boolValue else {
            throw SaveError.parentDirectoryMissing
        }
        if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory),
           isDirectory.boolValue {
            throw SaveError.pathIsDirectory
        }

        // Re-check identity at the moment of writing. The watcher is a UX
        // affordance; THIS is what actually enforces "no silent clobber" — it
        // closes the window between the last event and this write.
        if !force, try hasChangedOnDisk() { return .conflict }

        let data = profile.encode(text)

        // Write through a symlink to the file it points at, never at the link
        // itself. Measured on APFS: `replaceItemAt` on a symlink path *throws*
        // (the save silently fails), and `Data.write(.atomic)` *destroys* the
        // link, leaving a regular file where the user had a link. Both outcomes
        // are unacceptable in dotfile and .venv layouts, where symlinked source
        // is common. Resolving first is identity for ordinary files.
        let writeTarget = url.resolvingSymlinksInPath()

        do {
            if FileManager.default.fileExists(atPath: writeTarget.path) {
                // `.itemReplacementDirectory` with `appropriateFor:` is what
                // guarantees the temp file lands on the SAME VOLUME — a
                // cross-device replace fails outright with EXDEV rather than
                // silently copying. It also keeps the temp file out of the
                // project directory, so it never fires file-tree events or
                // flickers into the sidebar.
                let stagingDirectory = try FileManager.default.url(
                    for: .itemReplacementDirectory,
                    in: .userDomainMask,
                    appropriateFor: writeTarget,
                    create: true
                )
                defer { try? FileManager.default.removeItem(at: stagingDirectory) }

                let temporary = stagingDirectory
                    .appendingPathComponent(writeTarget.lastPathComponent)
                try writeDurably(data, to: temporary)

                // The only replace primitive measured to preserve BOTH POSIX
                // permissions and extended attributes; raw rename(2) silently
                // drops both.
                _ = try FileManager.default.replaceItemAt(writeTarget, withItemAt: temporary)
            } else {
                try data.write(to: writeTarget, options: .atomic)
            }
        } catch let error as SaveError {
            throw error
        } catch {
            throw SaveError.writeFailed(error.localizedDescription)
        }

        savedText = text
        // Record what we just wrote, so the watcher event this triggers is
        // recognized as ours and not reported as an external change.
        lastKnownIdentity = try DiskIdentity.afterWriting(data, to: url)
        return .saved
    }

    // MARK: - External change

    /// What the file on disk is doing relative to this buffer.
    public enum DiskState: Equatable, Sendable {
        /// Disk matches what we last knew. Nothing to do.
        case unchanged
        /// Changed externally, and the buffer is clean — safe to reload.
        case changedWhileClean
        /// Changed externally with unsaved edits here. Requires a human choice;
        /// never resolved automatically (N4).
        case conflict
        /// The file is gone. The buffer is kept either way; a save recreates it.
        case deleted
    }

    /// Compare the buffer against the file, for a watcher event or a window
    /// becoming active.
    ///
    /// A change whose content matches what we last wrote is *our own* save and
    /// reports `.unchanged`. A change whose content happens to equal our
    /// unsaved buffer is convergence, not a conflict — there is nothing to
    /// choose between.
    public func compareWithDisk() throws -> DiskState {
        guard let current = try DiskIdentity.read(at: url) else {
            return lastKnownIdentity == nil ? .unchanged : .deleted
        }
        guard let known = lastKnownIdentity else { return .conflict }

        if current.hasSameContent(as: known) { return .unchanged }

        if isDirty {
            // The other writer may have arrived at exactly our text.
            let ours = profile.encode(text)
            if let ourIdentity = try? DiskIdentity.afterWriting(ours, to: url),
               current.hasSameContent(as: ourIdentity) {
                return .unchanged
            }
            return .conflict
        }
        return .changedWhileClean
    }

    /// Write bytes and flush them to the device before returning.
    ///
    /// `rename(2)` already guarantees the destination always exists even across
    /// a crash, so the file is never truncated. The `fsync` adds that the
    /// *contents* reached storage before the rename publishes them — without
    /// it, a crash can leave the new name pointing at unwritten blocks.
    ///
    /// Deliberately `fsync` and not `F_FULLFSYNC`: measured here at 0.4 ms vs
    /// 5.3 ms per save. `F_FULLFSYNC` additionally orders the drive's own
    /// cache, which only matters for sudden power loss, and 13× on every save
    /// is the wrong trade for an editor. It belongs on an explicit flush at
    /// quit or sleep, not on the typing path.
    private func writeDurably(_ data: Data, to url: URL) throws {
        let descriptor = open(url.path, O_WRONLY | O_CREAT | O_TRUNC, 0o644)
        guard descriptor >= 0 else {
            throw SaveError.writeFailed(String(cString: strerror(errno)))
        }
        defer { close(descriptor) }

        var written = 0
        try data.withUnsafeBytes { buffer in
            guard let base = buffer.baseAddress else { return }
            while written < buffer.count {
                let result = write(descriptor, base + written, buffer.count - written)
                guard result > 0 else {
                    throw SaveError.writeFailed(String(cString: strerror(errno)))
                }
                written += result
            }
        }
        guard fsync(descriptor) == 0 else {
            throw SaveError.writeFailed(String(cString: strerror(errno)))
        }
    }

    /// Whether the file differs from what we last knew — the save-time gate.
    private func hasChangedOnDisk() throws -> Bool {
        guard let current = try DiskIdentity.read(at: url) else {
            // Deleted. Recreating it is not a clobber.
            return false
        }
        guard let known = lastKnownIdentity else {
            // We believed this file did not exist, and it does.
            return true
        }
        return !current.hasSameContent(as: known)
    }

    /// Discard the buffer and take what is on disk.
    ///
    /// Only valid when the caller knows there is nothing to lose — a clean
    /// buffer, or a human who explicitly chose "use theirs".
    ///
    /// Refuses while an agent holds the lock. Every caller today reloads only a
    /// clean buffer, so this was never reachable, but a reload landing under a
    /// writer would replace the text it is editing mid-edit — the exact
    /// interleaving the lock exists to prevent.
    public func reloadFromDisk() throws {
        guard lockedBy == .human else { throw ReloadError.lockedByAgent }
        let data = try Data(contentsOf: url)
        let (loaded, loadedProfile) = try FileTextProfile.decode(data)
        text = loaded
        savedText = loaded
        profile = loadedProfile
        lastKnownIdentity = try DiskIdentity.read(at: url)
        revision += 1
    }
}
