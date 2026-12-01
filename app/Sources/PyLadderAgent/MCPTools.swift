import Foundation

/// What an agent can do to the open workspace.
///
/// Modelled on Pencil, whose MCP talks to the running app's memory rather than
/// to files: every tool here addresses a **document the editor has open**, and
/// there is deliberately no tool that takes an arbitrary path. An agent cannot
/// reach a file the human is not looking at, which is what keeps its work
/// visible and reviewable rather than something discovered later in a diff.
public enum MCPTools {

    /// The tool list returned from `tools/list`.
    ///
    /// Descriptions are written for the model, not for a human reading source:
    /// they state the constraint that makes each call succeed, because a model
    /// that learns the rule from the schema does not have to learn it from an
    /// error.
    public static var definitions: [[String: Any]] {
        [
            [
                "name": "list_open_files",
                "description": """
                    List the files currently open in the editor, with their \
                    unsaved state. Call this first: every other tool addresses \
                    one of these files, and no tool can reach a file that is \
                    not open.
                    """,
                "inputSchema": ["type": "object", "properties": [:]],
            ],
            [
                "name": "read_file",
                "description": """
                    Read the current contents of an open file, including \
                    unsaved changes. This is what the human sees, which is not \
                    necessarily what is on disk.
                    """,
                "inputSchema": [
                    "type": "object",
                    "properties": [
                        "path": ["type": "string", "description": "Path of an open file."],
                    ],
                    "required": ["path"],
                ],
            ],
            [
                "name": "edit_file",
                "description": """
                    Replace an exact snippet in an open file. `old_text` must \
                    appear EXACTLY ONCE in the file — include surrounding \
                    lines until it is unique. The edit is rejected rather than \
                    guessed if the snippet is missing or ambiguous, so include \
                    enough context to be certain.
                    """,
                "inputSchema": [
                    "type": "object",
                    "properties": [
                        "path": ["type": "string", "description": "Path of an open file."],
                        "old_text": [
                            "type": "string",
                            "description": "The exact text to replace. Must be unique.",
                        ],
                        "new_text": [
                            "type": "string",
                            "description": "What to put in its place.",
                        ],
                    ],
                    "required": ["path", "old_text", "new_text"],
                ],
            ],
            [
                "name": "save_file",
                "description": """
                    Write an open file to disk. Refuses if the file changed on \
                    disk since it was loaded, rather than overwriting someone \
                    else's work.
                    """,
                "inputSchema": [
                    "type": "object",
                    "properties": [
                        "path": ["type": "string", "description": "Path of an open file."],
                    ],
                    "required": ["path"],
                ],
            ],
        ]
    }
}
