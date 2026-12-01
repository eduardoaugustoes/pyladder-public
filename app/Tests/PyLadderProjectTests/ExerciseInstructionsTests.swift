import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryExercise {
    let root: URL

    init(readme: String = "# Task\n\nFix the bug.\n") {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-exercise-\(UUID().uuidString)")
        let source = root.appendingPathComponent("src")
        try? FileManager.default.createDirectory(
            at: source, withIntermediateDirectories: true
        )
        try? Data(readme.utf8).write(to: root.appendingPathComponent("README.md"))
        try? Data("print('hi')\n".utf8)
            .write(to: source.appendingPathComponent("main.py"))
        try? Data("def solve(): ...\n".utf8)
            .write(to: source.appendingPathComponent("solver.py"))
    }

    var readmeURL: URL { root.appendingPathComponent("README.md") }
    var entryURL: URL { root.appendingPathComponent("src/main.py") }

    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

/// The exercise brief beside the editor.
///
/// The property under test is that **the brief survives normal work**. It is
/// not a `SplitMode` case precisely because the mode is reassigned from the
/// clicked file's extension on every open (`ProjectSession.swift:403`) — so the
/// test that matters is opening a Python file and finding the brief still
/// there. A brief that vanished the moment the learner started working would
/// look like a rendering bug rather than the design mistake it is.
@Suite("Exercise instructions stay beside the editor")
@MainActor
struct ExerciseInstructionsTests {

    @Test("the brief is read from disk")
    func loadsTheMarkdown() {
        let exercise = TemporaryExercise(readme: "# Word Container\n")
        defer { exercise.cleanUp() }

        let instructions = ExerciseInstructions.load(from: exercise.readmeURL)

        #expect(instructions?.markdown == "# Word Container\n")
        #expect(instructions?.title == "README.md")
    }

    /// A workspace damaged after it was prepared must not take the editor with
    /// it: `load_exercise` already refuses a manifest naming a missing file
    /// (`exercises.py:119-124`), so reaching here means something else broke.
    @Test("a missing brief is absent, not fatal")
    func missingFileIsNil() {
        let exercise = TemporaryExercise()
        defer { exercise.cleanUp() }

        #expect(ExerciseInstructions.load(
            from: exercise.root.appendingPathComponent("GONE.md")
        ) == nil)
    }

    @Test("opening an exercise loads its brief and its entry file")
    func opensBriefAndEntry() {
        let exercise = TemporaryExercise()
        defer { exercise.cleanUp() }
        let session = ProjectSession()

        session.openExercise(
            root: exercise.root,
            instructions: exercise.readmeURL,
            entry: exercise.entryURL
        )

        #expect(session.instructions?.title == "README.md")
        #expect(session.activeDocument?.url.lastPathComponent == "main.py")
    }

    /// The property the whole design rests on.
    @Test("the brief survives opening another file")
    func briefSurvivesNavigation() {
        let exercise = TemporaryExercise()
        defer { exercise.cleanUp() }
        let session = ProjectSession()
        session.openExercise(
            root: exercise.root,
            instructions: exercise.readmeURL,
            entry: exercise.entryURL
        )

        session.openPair(for: exercise.root.appendingPathComponent("src/solver.py"))

        #expect(session.instructions?.title == "README.md")
    }

    /// Opening a Markdown file switches `splitMode` to `.markdown`. The brief
    /// must not be the thing that moves — the preview pane and the brief are
    /// different things showing different files.
    @Test("the brief is not the Markdown preview")
    func briefIsNotThePreview() {
        let exercise = TemporaryExercise()
        defer { exercise.cleanUp() }
        let session = ProjectSession()
        session.openExercise(
            root: exercise.root,
            instructions: exercise.readmeURL,
            entry: exercise.entryURL
        )

        session.openPair(for: exercise.readmeURL)

        #expect(session.splitMode == .markdown)
        #expect(session.instructions?.title == "README.md")
    }

    /// A brief left behind would sit beside an unrelated project describing
    /// tasks for files that are no longer open.
    @Test("opening a plain project clears the brief")
    func openingAnotherProjectClearsIt() {
        let exercise = TemporaryExercise()
        let other = TemporaryExercise()
        defer {
            exercise.cleanUp()
            other.cleanUp()
        }
        let session = ProjectSession()
        session.openExercise(
            root: exercise.root,
            instructions: exercise.readmeURL,
            entry: exercise.entryURL
        )

        session.open(other.root)

        #expect(session.instructions == nil)
    }
}
