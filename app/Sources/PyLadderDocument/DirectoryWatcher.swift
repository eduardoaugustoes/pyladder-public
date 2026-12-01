import Foundation
import CoreServices

/// Watches a project directory and reports what changed inside it.
///
/// **Why a directory and not the open files.** An atomic save replaces the file
/// rather than writing into it, so the inode changes on every save — ours or
/// anyone else's. A `DispatchSource` watcher registered on a file *descriptor*
/// therefore ends up holding an orphaned, unlinked inode: it reports one
/// deletion and then goes permanently silent, and every later external edit is
/// invisible. Measured, not theorized. Directory inodes survive the swap, so the
/// watch is registered one level up and every event is matched back to the
/// documents that live there.
///
/// **Why FSEvents and not kqueue.** Besides surviving replaces, FSEvents tags
/// events that our own process caused (`kFSEventStreamEventFlagOwnEvent`, via
/// `MarkSelf`). That is a kernel-attested fact, and it replaces the usual
/// suppression-window hack for "was that change mine?" — a timer either drops
/// real external changes or fires anyway under load, while this is exact.
public final class DirectoryWatcher: @unchecked Sendable {

    /// Something changed inside the watched tree.
    public struct Change: Sendable, Equatable {
        public let url: URL
        /// The change was caused by this process. Not a conflict — but still
        /// worth consuming, because it is how a document learns its save landed.
        public let isOurOwnWrite: Bool
        public let isDirectory: Bool
        public let created: Bool
        public let removed: Bool
        public let renamed: Bool
        public let modified: Bool
    }

    /// Events were dropped by the kernel or coalesced away, so the reported set
    /// is incomplete and the tree must be re-scanned from disk.
    ///
    /// Happens under rename storms — a branch switch across a large repo.
    /// Ignoring it is a real bug: the UI silently diverges from the filesystem.
    public struct RescanRequired: Sendable, Equatable {
        public let url: URL
    }

    private let root: URL
    private let queue: DispatchQueue
    private var stream: FSEventStreamRef?

    /// Delivered on `queue`, never on the main actor. Consumers hop themselves;
    /// this type must not know about UI.
    private let onChange: @Sendable ([Change]) -> Void
    private let onRescanRequired: @Sendable (RescanRequired) -> Void

    public init(
        root: URL,
        queue: DispatchQueue = DispatchQueue(label: "pyladder.directory-watcher"),
        onChange: @escaping @Sendable ([Change]) -> Void,
        onRescanRequired: @escaping @Sendable (RescanRequired) -> Void = { _ in }
    ) {
        // Resolve once: FSEvents reports resolved paths, so an unresolved root
        // (/var vs /private/var) would fail every path comparison.
        self.root = root.resolvingSymlinksInPath()
        self.queue = queue
        self.onChange = onChange
        self.onRescanRequired = onRescanRequired
    }

    deinit { stop() }

    public func start() {
        guard stream == nil else { return }

        // The stream holds a retained box with a WEAK reference, not the
        // watcher itself. An unretained `self` let a callback already running
        // on `queue` take a strong reference while `deinit` ran, and the
        // runtime aborted ("deallocated with non-zero retain count"). A weak
        // load of an object being destroyed returns nil instead.
        let box = Unmanaged.passRetained(WeakWatcher(self)).toOpaque()
        var context = FSEventStreamContext(
            version: 0,
            info: box,
            retain: nil,
            release: { info in
                guard let info else { return }
                Unmanaged<WeakWatcher>.fromOpaque(info).release()
            },
            copyDescription: nil
        )

        let flags = UInt32(
            kFSEventStreamCreateFlagFileEvents      // per-file paths, not just directories
            | kFSEventStreamCreateFlagUseCFTypes
            | kFSEventStreamCreateFlagMarkSelf      // tag our own writes
            | kFSEventStreamCreateFlagNoDefer       // fire on the leading edge
        )

        guard let created = FSEventStreamCreate(
            nil,
            { _, info, count, paths, flags, _ in
                guard let info,
                      let watcher = Unmanaged<WeakWatcher>.fromOpaque(info)
                        .takeUnretainedValue().watcher
                else { return }
                watcher.handle(count: count, paths: paths, flags: flags)
            },
            &context,
            [self.root.path] as CFArray,
            FSEventStreamEventId(kFSEventStreamEventIdSinceNow),
            // 50ms: long enough to coalesce a burst, short enough to feel live.
            // Apple guarantees at least one notification AFTER the last change,
            // so coalescing can lose intermediate states but never the final one.
            0.05,
            flags
        ) else {
            // FSEventStreamCreate copied nothing, so the box is still ours.
            Unmanaged<WeakWatcher>.fromOpaque(box).release()
            return
        }

        FSEventStreamSetDispatchQueue(created, queue)
        FSEventStreamStart(created)
        stream = created
    }

    public func stop() {
        guard let stream else { return }
        FSEventStreamStop(stream)
        FSEventStreamInvalidate(stream)
        FSEventStreamRelease(stream)
        self.stream = nil
    }

    private func handle(
        count: Int,
        paths: UnsafeMutableRawPointer,
        flags: UnsafePointer<FSEventStreamEventFlags>
    ) {
        let pathArray = unsafeBitCast(paths, to: NSArray.self)
        var changes: [Change] = []

        for index in 0..<count {
            guard let path = pathArray[index] as? String else { continue }
            let flag = flags[index]

            // The kernel dropped events or coalesced a rename storm: what we
            // have is incomplete, so the caller must re-read from disk.
            if flag & UInt32(kFSEventStreamEventFlagMustScanSubDirs) != 0
                || flag & UInt32(kFSEventStreamEventFlagKernelDropped) != 0
                || flag & UInt32(kFSEventStreamEventFlagUserDropped) != 0 {
                onRescanRequired(RescanRequired(url: URL(fileURLWithPath: path)))
                continue
            }

            changes.append(Change(
                url: URL(fileURLWithPath: path),
                isOurOwnWrite: flag & UInt32(kFSEventStreamEventFlagOwnEvent) != 0,
                isDirectory: flag & UInt32(kFSEventStreamEventFlagItemIsDir) != 0,
                created: flag & UInt32(kFSEventStreamEventFlagItemCreated) != 0,
                removed: flag & UInt32(kFSEventStreamEventFlagItemRemoved) != 0,
                renamed: flag & UInt32(kFSEventStreamEventFlagItemRenamed) != 0,
                modified: flag & UInt32(kFSEventStreamEventFlagItemModified) != 0
            ))
        }

        guard !changes.isEmpty else { return }
        onChange(changes)
    }
}

/// What the FSEvents stream holds instead of the watcher: a weak reference, so
/// the stream can never keep, or revive, a watcher that is being destroyed.
private final class WeakWatcher {
    weak var watcher: DirectoryWatcher?
    init(_ watcher: DirectoryWatcher) { self.watcher = watcher }
}
