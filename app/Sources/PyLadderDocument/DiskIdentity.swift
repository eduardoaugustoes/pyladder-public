import Foundation
import CryptoKit

/// What a file looked like on disk the last time we knew for certain.
///
/// Used for two questions that timestamps alone cannot answer:
///
/// 1. **"Did someone else change this file?"** — asked before every write, so a
///    save can never silently clobber an external edit (N3).
/// 2. **"Was that change ours?"** — asked when a watcher event arrives, so our
///    own save does not present itself to the user as an external change.
///
/// Content is the authority; metadata is only a fast path. Timestamps are not
/// sufficient identity: file-system event ordering is arbitrary (our own write
/// can be reported after we have already recorded its result), and some volumes
/// still carry one-second modification-time granularity, so two writes in the
/// same second are indistinguishable by `mtime`. Comparing what the bytes
/// actually hash to is immune to both.
public struct DiskIdentity: Sendable, Equatable {
    /// Volume the file lives on. With `inode`, uniquely identifies a file.
    public let device: Int
    /// Which file this is. Changes on every atomic replace — measured, and the
    /// reason change detection watches directories rather than descriptors.
    public let inode: UInt64
    public let size: Int
    public let modifiedAt: Date
    /// SHA-256 of the exact bytes. The authority when metadata is ambiguous.
    public let contentHash: Data

    public init(device: Int, inode: UInt64, size: Int, modifiedAt: Date, contentHash: Data) {
        self.device = device
        self.inode = inode
        self.size = size
        self.modifiedAt = modifiedAt
        self.contentHash = contentHash
    }

    /// Read the current identity of a file, or `nil` if it does not exist.
    ///
    /// Throws only when the path exists but cannot be read — a distinction that
    /// matters, because "deleted" and "unreadable" call for different handling.
    public static func read(at url: URL) throws -> DiskIdentity? {
        var status = stat()
        guard stat(url.path, &status) == 0 else {
            return nil  // ENOENT and friends: the file is simply not there.
        }

        let data = try Data(contentsOf: url)
        return DiskIdentity(
            device: Int(status.st_dev),
            inode: UInt64(status.st_ino),
            size: data.count,
            modifiedAt: Date(timeIntervalSince1970: TimeInterval(status.st_mtimespec.tv_sec)
                + TimeInterval(status.st_mtimespec.tv_nsec) / 1_000_000_000),
            contentHash: Data(SHA256.hash(data: data))
        )
    }

    /// Identity for bytes we are about to write, given the file we wrote them to.
    ///
    /// Recorded immediately after a save so a watcher event describing *our own*
    /// write can be recognized and consumed rather than surfaced as a conflict.
    public static func afterWriting(_ data: Data, to url: URL) throws -> DiskIdentity? {
        var status = stat()
        guard stat(url.path, &status) == 0 else { return nil }
        return DiskIdentity(
            device: Int(status.st_dev),
            inode: UInt64(status.st_ino),
            size: data.count,
            modifiedAt: Date(timeIntervalSince1970: TimeInterval(status.st_mtimespec.tv_sec)
                + TimeInterval(status.st_mtimespec.tv_nsec) / 1_000_000_000),
            contentHash: Data(SHA256.hash(data: data))
        )
    }

    /// Whether these identities describe the same *content*.
    ///
    /// Deliberately ignores inode and timestamp: an atomic replace changes both
    /// while leaving content untouched, and a file whose bytes we already have
    /// is not a change worth interrupting anyone about — even if another tool
    /// rewrote it with identical content.
    public func hasSameContent(as other: DiskIdentity) -> Bool {
        contentHash == other.contentHash
    }
}
