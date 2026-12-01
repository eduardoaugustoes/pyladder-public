// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "PyLadder",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "PyLadderKit", targets: ["PyLadderKit"]),
        // Independent, reusable editor component — depends on NOTHING from
        // PyLadder, so it could be lifted into another app unchanged.
        .library(name: "PyLadderEditor", targets: ["PyLadderEditor"]),
        // Exported so the agent surface can be driven from outside the app —
        // an end-to-end harness that speaks real HTTP to the real server is
        // the only way to prove a client can actually connect.
        .library(name: "PyLadderAgent", targets: ["PyLadderAgent"]),
        .library(name: "PyLadderDocument", targets: ["PyLadderDocument"]),
        .library(name: "PyLadderProject", targets: ["PyLadderProject"]),
        .library(name: "PyLadderMarkdown", targets: ["PyLadderMarkdown"]),
        .library(name: "PyLadderLanguages", targets: ["PyLadderLanguages"]),
    ],
    targets: [
        .target(name: "PyLadderKit"),
        .testTarget(
            name: "PyLadderKitTests",
            dependencies: ["PyLadderKit"]
        ),
        .target(name: "PyLadderEditor"),
        .testTarget(
            name: "PyLadderEditorTests",
            dependencies: ["PyLadderEditor"]
        ),
        // The file layer: owns a file's bytes, its on-disk identity, and the
        // conflict decision. Sits ABOVE the editor and never reaches into it.
        .target(name: "PyLadderDocument"),
        .testTarget(
            name: "PyLadderDocumentTests",
            dependencies: ["PyLadderDocument"]
        ),
        // The project layer: what a folder is configured to be, which Python
        // runs it, and how its files are laid out. Knows about files, never
        // about agents or views.
        .target(name: "PyLadderProject", dependencies: ["PyLadderDocument"]),
        .testTarget(
            name: "PyLadderProjectTests",
            dependencies: ["PyLadderProject", "PyLadderDocument"]
        ),
        // The agent surface: MCP over loopback HTTP, addressing the documents
        // the editor already has open. Speaks the protocol; owns no editing
        // logic of its own.
        .target(name: "PyLadderAgent", dependencies: ["PyLadderDocument"]),
        .testTarget(
            name: "PyLadderAgentTests",
            dependencies: ["PyLadderAgent", "PyLadderDocument"]
        ),
        // Markdown → styled text. A pure transform: a String goes in, an
        // NSAttributedString comes out, and nothing else is touched. It lived in
        // the app target until the preview pane shipped two bugs no test could
        // reach, because an executable target cannot be imported by a test one.
        // Knows about text, never about files, projects, or views.
        .target(name: "PyLadderMarkdown"),
        .testTarget(
            name: "PyLadderMarkdownTests",
            dependencies: ["PyLadderMarkdown"]
        ),
        // One value per language: which grammar, highlighter, indentation and
        // folds the editor and typing practice use. Sits ABOVE the editor so
        // the editor itself still depends on nothing from PyLadder.
        .target(name: "PyLadderLanguages", dependencies: ["PyLadderEditor"]),
        .testTarget(
            name: "PyLadderLanguagesTests",
            dependencies: ["PyLadderLanguages", "PyLadderEditor"]
        ),
        .executableTarget(
            name: "PyLadderApp",
            dependencies: [
                "PyLadderKit", "PyLadderEditor", "PyLadderDocument", "PyLadderProject",
                "PyLadderAgent", "PyLadderMarkdown", "PyLadderLanguages",
            ]
        ),
    ]
)
