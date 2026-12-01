import Foundation
import PyLadderDocument

/// What the MCP tools are allowed to reach.
///
/// A protocol rather than a direct reference to the workspace, so the agent
/// layer depends on *what it needs* rather than on the app's session type —
/// and so the whole tool surface can be tested against a fake without a window,
/// a project, or a running server.
@MainActor
public protocol AgentWorkspace: AnyObject {
    /// The documents the editor has open. The agent can reach nothing else.
    var agentDocuments: [TextDocument] { get }
}

/// Turns MCP tool calls into operations on open documents.
///
/// Every path is resolved against the open set rather than the filesystem. An
/// agent cannot open a file, cannot reach one the human closed, and cannot
/// touch anything outside the workspace — which is what keeps its work visible
/// rather than discovered later in a diff.
@MainActor
public final class MCPToolHandler {
    private weak var workspace: (any AgentWorkspace)?
    /// Names the lock this agent holds, so a second agent is refused and the
    /// editor can say who is typing.
    private let agentLabel: String

    public init(workspace: any AgentWorkspace, agentLabel: String = "Claude") {
        self.workspace = workspace
        self.agentLabel = agentLabel
    }

    /// Dispatch one `tools/call`.
    public func call(name: String, arguments: [String: Any], id: MCPProtocol.RequestID?) -> Data {
        guard let workspace else {
            return MCPProtocol.toolFailure("The editor is not available.", id: id)
        }

        switch name {
        case "list_open_files":
            return listOpenFiles(workspace, id: id)
        case "read_file":
            return readFile(workspace, arguments: arguments, id: id)
        case "edit_file":
            return editFile(workspace, arguments: arguments, id: id)
        case "save_file":
            return saveFile(workspace, arguments: arguments, id: id)
        default:
            return MCPProtocol.error(
                code: MCPProtocol.Code.methodNotFound,
                message: "No tool named \(name)",
                id: id
            )
        }
    }

    // MARK: Tools

    private func listOpenFiles(_ workspace: any AgentWorkspace, id: MCPProtocol.RequestID?) -> Data {
        let documents = workspace.agentDocuments
        guard !documents.isEmpty else {
            // Phrased as an instruction, not a complaint: the model can act on
            // "open a file first" and cannot act on "error".
            return MCPProtocol.toolSuccess(
                "No files are open. Ask the user to open one in PyLadder first.",
                id: id
            )
        }

        let lines = documents.map { document in
            let state = document.isDirty ? " (unsaved changes)" : ""
            return "\(document.url.path)\(state)"
        }
        return MCPProtocol.toolSuccess(lines.joined(separator: "\n"), id: id)
    }

    private func readFile(
        _ workspace: any AgentWorkspace,
        arguments: [String: Any],
        id: MCPProtocol.RequestID?
    ) -> Data {
        guard let path = arguments["path"] as? String else {
            return MCPProtocol.toolFailure("Missing `path`.", id: id)
        }
        guard let document = document(matching: path, in: workspace) else {
            return notOpen(path, workspace, id: id)
        }
        return MCPProtocol.toolSuccess(document.text, id: id)
    }

    private func editFile(
        _ workspace: any AgentWorkspace,
        arguments: [String: Any],
        id: MCPProtocol.RequestID?
    ) -> Data {
        guard let path = arguments["path"] as? String,
              let oldText = arguments["old_text"] as? String,
              let newText = arguments["new_text"] as? String else {
            return MCPProtocol.toolFailure(
                "`edit_file` needs `path`, `old_text` and `new_text`.", id: id
            )
        }
        guard let document = document(matching: path, in: workspace) else {
            return notOpen(path, workspace, id: id)
        }

        // One writer at a time. Taking the lock is what makes the edit
        // reviewable — the editor goes read-only and says who is typing.
        let writer = TextDocument.Writer.agent(label: agentLabel)
        guard document.acquireLock(for: writer) else {
            return MCPProtocol.toolFailure(
                "Another agent is editing \(document.url.lastPathComponent).", id: id
            )
        }
        defer { document.releaseLock() }

        let outcome = document.apply(
            .init(anchor: oldText, replacement: newText), as: writer
        )

        switch outcome {
        case .applied(let revision):
            return MCPProtocol.toolSuccess(
                "Edited \(document.url.lastPathComponent) (revision \(revision)).", id: id
            )
        case .anchorNotFound:
            // Says what to do about it, since a model that is told the fix does
            // not have to guess at one.
            return MCPProtocol.toolFailure("""
                `old_text` was not found in \(document.url.lastPathComponent). \
                Read the file again — it may have changed — and copy the exact \
                text you mean to replace.
                """, id: id)
        case .anchorAmbiguous(let occurrences):
            return MCPProtocol.toolFailure("""
                `old_text` appears \(occurrences) times in \
                \(document.url.lastPathComponent). Include more surrounding \
                lines so it matches exactly once.
                """, id: id)
        case .locked(let by):
            return MCPProtocol.toolFailure("\(document.url.lastPathComponent) is locked by \(by).", id: id)
        case .invalidRange:
            return MCPProtocol.toolFailure("The edit range was invalid.", id: id)
        }
    }

    private func saveFile(
        _ workspace: any AgentWorkspace,
        arguments: [String: Any],
        id: MCPProtocol.RequestID?
    ) -> Data {
        guard let path = arguments["path"] as? String else {
            return MCPProtocol.toolFailure("Missing `path`.", id: id)
        }
        guard let document = document(matching: path, in: workspace) else {
            return notOpen(path, workspace, id: id)
        }

        do {
            switch try document.save() {
            case .saved:
                return MCPProtocol.toolSuccess(
                    "Saved \(document.url.lastPathComponent).", id: id
                )
            case .unchanged:
                return MCPProtocol.toolSuccess("No changes to save.", id: id)
            case .conflict:
                return MCPProtocol.toolFailure("""
                    \(document.url.lastPathComponent) changed on disk since it \
                    was opened. It was NOT overwritten. Ask the user to resolve it.
                    """, id: id)
            }
        } catch {
            return MCPProtocol.toolFailure("Could not save: \(error)", id: id)
        }
    }

    // MARK: Resolving paths

    /// Find an open document by path.
    ///
    /// Accepts a full path, or a **bare filename** for a model working from a
    /// listing. Resolution is only ever against the open set.
    ///
    /// The distinction between those two forms is load-bearing. Falling back to
    /// basename matching for *any* unmatched path silently redirects a write:
    /// with `prod/config.py` open, an agent asking to edit `scratch/config.py`
    /// was told "Edited config.py" and the production file was rewritten. The
    /// response named the basename, so it was indistinguishable from the edit
    /// the agent intended. A path that names a directory means that file and no
    /// other; if it is not open, the answer is no.
    private func document(
        matching path: String,
        in workspace: any AgentWorkspace
    ) -> TextDocument? {
        let documents = workspace.agentDocuments
        let target = URL(fileURLWithPath: path).resolvingSymlinksInPath()

        if let exact = documents.first(where: {
            $0.url.resolvingSymlinksInPath() == target
        }) { return exact }

        // Only a bare filename may match by name, and only when unambiguous —
        // two open `__init__.py` must not resolve to whichever came first.
        guard !path.contains("/") else { return nil }
        let named = documents.filter { $0.url.lastPathComponent == path }
        return named.count == 1 ? named.first : nil
    }

    private func notOpen(
        _ path: String,
        _ workspace: any AgentWorkspace,
        id: MCPProtocol.RequestID?
    ) -> Data {
        let open = workspace.agentDocuments.map(\.url.path)
        guard !open.isEmpty else {
            return MCPProtocol.toolFailure(
                "No files are open in PyLadder. Ask the user to open one.", id: id
            )
        }
        return MCPProtocol.toolFailure("""
            \(path) is not open in PyLadder. Open files are:
            \(open.joined(separator: "\n"))
            """, id: id)
    }
}
