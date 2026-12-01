import Foundation

/// The export seam to intelligence: absorbs `DataPoint`s and persists them.
///
/// Mirrors the Python trainer's `DataSink` Protocol (`trainer/datasink.py`) —
/// a narrow surface that decouples measurement from WHERE points land. `FileSink`
/// appends JSONL now; an `HttpSink` conformer can externalize later without any
/// change to the capture/typing layers that call `write`.
public protocol DataSink: Sendable {
    /// Append these points to the pool. Must be atomic per call at the line
    /// level: a partially written line would corrupt the JSONL contract.
    func write(_ points: [DataPoint]) throws
}

/// Default local backend: an append-only JSONL file, one JSON object per line,
/// byte-compatible with the trainer's reader (`FileSink.read_all` /
/// `DataPoint.from_record`).
///
/// Single-writer discipline (spec §Concurrency): `PyLadder` is the SOLE writer
/// of `pyladder-points.jsonl`; the trainer only ever reads it. This sink appends
/// under a serial queue so concurrent `write` calls from the app never interleave
/// two lines. It never reads or truncates — the pool is grow-only.
///
/// Wire compatibility: each line is `JSONEncoder` output of a `DataPoint`, whose
/// `CodingKeys` emit exactly the contract keys `{ts, source, concept, item,
/// metric, value, schema_version}`. Python decodes each line with `json.loads`
/// and `DataPoint.from_record`, which ignores unknown keys and coerces `value`
/// to `float`, so spacing/key-order differences between the encoders are
/// irrelevant to interop — only the keys and value types matter.
public final class FileSink: DataSink, @unchecked Sendable {
    /// PyLadder's own pool, beside the trainer's package. Resolved relative to
    /// this source file's repo layout by default so a clone writes to the same
    /// file the trainer's union reader looks for.
    public static let defaultPoolPath = FileSink.resolveDefaultPoolPath()

    private let url: URL
    private let queue = DispatchQueue(label: "ai.globalpha.pyladder.filesink")
    private let encoder: JSONEncoder

    /// Bind a sink to a pool file. The default targets `pyladder-points.jsonl`
    /// at the repository root, beside `trainer/`, where the trainer's union
    /// reader looks for it; tests pass a throwaway path for isolation.
    public init(path: String = FileSink.defaultPoolPath) {
        self.url = URL(fileURLWithPath: path)
        let encoder = JSONEncoder()
        // Stable key order aids diffing/inspection; irrelevant to the Python
        // reader (which is key-order agnostic) but keeps the file tidy.
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        self.encoder = encoder
    }

    /// The pool file's path (for callers that surface where data lands).
    public var poolPath: String { url.path }

    public func write(_ points: [DataPoint]) throws {
        guard !points.isEmpty else { return }
        var payload = Data()
        for point in points {
            payload.append(try encoder.encode(point))
            payload.append(0x0A)  // newline: one JSON object per line
        }
        try queue.sync {
            try appendCreatingIfNeeded(payload)
        }
    }

    /// Append bytes, creating the file (and its parent directory) on first
    /// write. A `FileHandle` opened for writing seeks to the end, so this is a
    /// true append — never a truncate.
    private func appendCreatingIfNeeded(_ payload: Data) throws {
        let manager = FileManager.default
        if !manager.fileExists(atPath: url.path) {
            try manager.createDirectory(
                at: url.deletingLastPathComponent(),
                withIntermediateDirectories: true
            )
            manager.createFile(atPath: url.path, contents: nil)
        }
        let handle = try FileHandle(forWritingTo: url)
        defer { try? handle.close() }
        try handle.seekToEnd()
        try handle.write(contentsOf: payload)
    }

    /// `…/python/pyladder-points.jsonl` at the repo root, resolved relative to
    /// this package's layout so a clone writes to the pool the trainer's union
    /// reader points at. PyLadder is the sole writer of this file.
    private static func resolveDefaultPoolPath() -> String {
        // …/app/Sources/PyLadderKit/DataSink.swift → up to …/app → repo root.
        let thisFile = URL(fileURLWithPath: #filePath)
        let repoRoot = thisFile
            .deletingLastPathComponent()  // PyLadderKit
            .deletingLastPathComponent()  // Sources
            .deletingLastPathComponent()  // app
        return repoRoot
            .appendingPathComponent("pyladder-points.jsonl")
            .path
    }
}
