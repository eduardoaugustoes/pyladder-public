import AppKit
import PyLadderDocument

/// Stands between ⌘Q and unsaved work.
///
/// A reflexive ⌘Q must not silently discard what someone typed. This is the one
/// place in the app where being minimal is not allowed: everything else can be
/// added later, but work lost at quit is gone.
///
/// The open documents are registered here rather than reached for, because the
/// app delegate cannot see into a SwiftUI `@State` session — and a guard that
/// cannot see the documents is a guard that always says yes.
@MainActor
final class UnsavedWorkGuard {
    static let shared = UnsavedWorkGuard()

    /// Keyed, not appended.
    ///
    /// A plain array grew every time a view's `.task` ran — which SwiftUI does
    /// more than once — so each re-registration added another closure holding
    /// its session alive forever, and the same document appeared several times
    /// in the quit prompt. A key makes re-registering replace rather than
    /// accumulate.
    private var sources: [String: () -> [TextDocument]] = [:]

    private init() {}

    /// Register a place unsaved documents can live, replacing any previous
    /// registration under the same key.
    func addSource(key: String, _ source: @escaping () -> [TextDocument]) {
        sources[key] = source
    }

    func removeSource(key: String) {
        sources.removeValue(forKey: key)
    }

    /// Every dirty document, each counted once even if two sources report it.
    var dirtyDocuments: [TextDocument] {
        var seen = Set<ObjectIdentifier>()
        return sources.values
            .flatMap { $0() }
            .filter { $0.isDirty && seen.insert(ObjectIdentifier($0)).inserted }
    }

    /// Decide whether the app may quit, asking the user when work would be lost.
    ///
    /// Returns `.terminateNow` when there is nothing to lose, and otherwise puts
    /// the decision in front of the person whose work it is.
    func shouldTerminate() -> NSApplication.TerminateReply {
        let dirty = dirtyDocuments
        guard !dirty.isEmpty else { return .terminateNow }

        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = dirty.count == 1
            ? "Save changes to \(dirty[0].url.lastPathComponent)?"
            : "Save changes to \(dirty.count) files?"
        alert.informativeText = "Your changes will be lost if you don't save them."
        alert.addButton(withTitle: "Save All")
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Discard Changes")

        switch alert.runModal() {
        case .alertFirstButtonReturn:
            return saveAll(dirty) ? .terminateNow : .terminateCancel
        case .alertThirdButtonReturn:
            // An explicit, deliberate discard — the only way work is dropped.
            return .terminateNow
        default:
            return .terminateCancel
        }
    }

    /// Save every dirty document, reporting anything that could not be written.
    ///
    /// A save that fails during quit must cancel the quit: proceeding would
    /// discard exactly the work the user just asked to keep.
    private func saveAll(_ documents: [TextDocument]) -> Bool {
        var failures: [String] = []

        for document in documents {
            do {
                let outcome = try document.save()
                if outcome == .conflict {
                    failures.append(
                        "\(document.url.lastPathComponent) changed on disk"
                    )
                }
            } catch {
                failures.append("\(document.url.lastPathComponent): \(error)")
            }
        }

        guard failures.isEmpty else {
            let alert = NSAlert()
            alert.alertStyle = .critical
            alert.messageText = "Couldn't save everything"
            alert.informativeText = failures.joined(separator: "\n")
            alert.addButton(withTitle: "Keep Editing")
            alert.runModal()
            return false
        }
        return true
    }
}
