import Foundation
import Observation

/// Which project a file opened from Finder belongs to.
///
/// Finder hands the app a file, but the workspace thinks in projects. Climbing
/// to the nearest `.pyladder` or `.git` keeps a file opened from anywhere in a
/// checkout inside that checkout's tree, tests pairing and all; a loose file
/// with no marker above it gets its own folder, so it still opens instead of
/// being refused.
public enum ProjectRoot {
    static let markers = [".pyladder", ".git"]

    /// `stoppingAt` bounds the climb; the default is the filesystem root.
    public static func locate(for file: URL, stoppingAt boundary: URL? = nil) -> URL {
        let file = file.resolvingSymlinksInPath()
        let boundary = boundary?.resolvingSymlinksInPath().standardizedFileURL.path
        var directory = file.deletingLastPathComponent().standardizedFileURL

        while true {
            if markers.contains(where: { directoryExists(directory.appendingPathComponent($0)) }) {
                return directory
            }
            let parent = directory.deletingLastPathComponent().standardizedFileURL
            let reachedTop = parent.path == directory.path || directory.path == boundary
            if reachedTop { return file.deletingLastPathComponent().standardizedFileURL }
            directory = parent
        }
    }

    private static func directoryExists(_ url: URL) -> Bool {
        var isDirectory: ObjCBool = false
        return FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory)
            && isDirectory.boolValue
    }
}

extension ProjectSession {
    /// Open a file the way Finder asks: switch to its project if needed, then
    /// place it exactly as a click in the file tree would — into its pane, with
    /// its test counterpart or Markdown preview. A file already inside the open
    /// project must not reopen the project, or every other tab would be closed
    /// under the user.
    public func openFile(_ url: URL) {
        let target = url.resolvingSymlinksInPath().standardizedFileURL
        let insideCurrent = root.map { target.path.hasPrefix($0.standardizedFileURL.path + "/") } ?? false
        if !insideCurrent {
            open(ProjectRoot.locate(for: target))
        }
        openPair(for: target)
    }
}

/// Files the system asked us to open, parked until the workspace can take them.
///
/// `application(_:open:)` fires before any SwiftUI view exists, and the
/// Projects screen owns its session as `@State`, out of the delegate's reach.
/// So the delegate only enqueues here, the shell switches to Projects when the
/// queue is non-empty, and the Projects screen drains it once it is on screen.
@MainActor
@Observable
public final class OpenFileRequests {
    public static let shared = OpenFileRequests()

    public private(set) var pending: [URL] = []

    public init() {}

    public func receive(_ urls: [URL]) {
        pending.append(contentsOf: urls)
    }

    public func drain() -> [URL] {
        defer { pending.removeAll() }
        return pending
    }
}
