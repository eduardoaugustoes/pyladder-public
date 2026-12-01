import PyLadderKit
import PyLadderProject
import SwiftUI

/// EXERCISES' two lenses: Problems and Workspace.
///
/// **Why a subject rather than a mode of Projects.** Projects is explicitly
/// *"a workspace, not a subject: nothing here is measured"*
/// (`Navigation.swift`). An exercise IS measured — it records a run with a
/// pass count and a duration — so filing it under Projects would break the one
/// rule that document uses to tell a subject from a peer.
///
/// **Why the workspace lens reuses `ProjectsScreen` rather than copying it.**
/// A seeded exercise is an ordinary folder: the tree, the editor, the pairing,
/// the interpreter discovery and the runner all work on it unchanged. That is
/// the whole reason exercises are authored as real directories. Rebuilding any
/// of it here would be a second copy to keep in step.
///
/// As with the APPLY screens, nothing in this file can be asserted directly —
/// `PyLadderApp` is an `executableTarget` with no test target. The discipline
/// lives one layer down, in `PyLadderKit` and `PyLadderProject`, which are
/// tested.

// MARK: - Problems

/// Pick an exercise.
///
/// Sparse on purpose, like `ApplyProblemsScreen`: the exercise's brief is the
/// thing that explains it, and duplicating that here would mean two
/// descriptions to keep true.
struct ExerciseProblemsScreen: View {
    let sidecar: any Sidecar
    /// Picking must also *go* there. Setting the workspace alone left the
    /// learner on the same list, which reads as a dead button — the lesson
    /// `ApplyProblemsScreen.onPick` already records.
    var onPick: ((ExerciseWorkspace) -> Void)?

    @State private var exercises: [ExerciseSummary] = []
    @State private var loadError: String?
    /// Which row is being prepared. Preparing copies a tree, so it is not
    /// instant, and a row that looks inert while it works invites a second
    /// click — which would race two copies into the same directory.
    @State private var opening: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header

                if let loadError {
                    Text(loadError)
                        .font(.system(size: 13, weight: .medium, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle)
                }

                VStack(spacing: 0) {
                    ForEach(
                        Array(exercises.enumerated()), id: \.element.id
                    ) { index, row in
                        if index > 0 {
                            Divider().overlay(PyLadderPalette.bgTop.opacity(0.6))
                        }
                        exerciseRow(row)
                    }
                }
                .background(
                    RoundedRectangle(cornerRadius: 12).fill(PyLadderPalette.card)
                )
            }
            .padding(28)
        }
        .task {
            do {
                exercises = try await sidecar.exercises()
                loadError = exercises.isEmpty ? "No exercises in the curriculum." : nil
            } catch {
                loadError = "Could not load exercises: \(error)"
            }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Pick an exercise")
                .font(.system(size: 22, weight: .heavy, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)
            Text(
                "A seeded project with planted bugs. "
                + "Read the brief, then make it green."
            )
                .font(.system(size: 12, weight: .medium, design: .rounded))
                .foregroundStyle(PyLadderPalette.subtle)
        }
    }

    private func exerciseRow(_ row: ExerciseSummary) -> some View {
        Button { open(row) } label: {
            HStack(spacing: 12) {
                Image(systemName: "shippingbox")
                    .font(.system(size: 13))
                    .foregroundStyle(PyLadderPalette.subtle)
                    .frame(width: 16)

                VStack(alignment: .leading, spacing: 2) {
                    Text(row.title)
                        .font(.system(size: 14, weight: .semibold, design: .rounded))
                        .foregroundStyle(PyLadderPalette.title)
                    if !row.summary.isEmpty {
                        Text(row.summary)
                            .font(
                                .system(size: 12, weight: .medium, design: .monospaced)
                            )
                            .foregroundStyle(PyLadderPalette.subtle)
                    }
                }

                Spacer()

                if opening == row.id {
                    ProgressView()
                        .controlSize(.small)
                } else if row.hasTimeLimit {
                    Text(ExerciseClock.budget(row.timeLimitSeconds))
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(PyLadderPalette.subtle.opacity(0.7))
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(opening != nil)
    }

    private func open(_ row: ExerciseSummary) {
        // Guarded rather than merely disabled: the button's disabled state is a
        // view detail, and two copies racing into one directory is not.
        guard opening == nil else { return }
        opening = row.id
        Task {
            defer { opening = nil }
            do {
                onPick?(try await sidecar.exerciseOpen(id: row.id, reset: false))
            } catch {
                loadError = "Could not open \(row.title): \(error)"
            }
        }
    }
}

// MARK: - Workspace

/// The exercise being worked on: the seeded project, plus the session clock.
///
/// The editor is `ProjectsScreen` unchanged. What this adds is the *frame* —
/// which exercise, how long it has taken, and the way back — because those are
/// the parts a workspace has no reason to know about.
struct ExerciseWorkspaceScreen: View {
    let workspace: ExerciseWorkspace
    @Binding var isFocusMode: Bool
    var onLeave: (() -> Void)?

    @State private var clock = ExerciseClock()

    var body: some View {
        VStack(spacing: 0) {
            // Hidden in focus mode with the rest of the chrome: focus means the
            // whole window is the work, and a timer is the single most
            // distracting thing to leave on screen.
            if !isFocusMode {
                banner
                Divider().overlay(Color.white.opacity(0.06))
            }
            ProjectsScreen(isFocusMode: $isFocusMode, exercise: workspace)
        }
        .onAppear { clock.start(limitSeconds: workspace.exercise.timeLimitSeconds) }
        .onDisappear { clock.stop() }
    }

    private var banner: some View {
        HStack(spacing: 14) {
            Button { onLeave?() } label: {
                Label("Exercises", systemImage: "chevron.left")
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
            }
            .buttonStyle(.plain)
            .foregroundStyle(PyLadderPalette.subtle)

            Text(workspace.exercise.title)
                .font(.system(size: 14, weight: .bold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)

            Spacer()

            Text(clock.elapsedLabel)
                .font(.system(size: 12, weight: .bold, design: .monospaced))
                // `streak` (amber) past the budget rather than `fail` (red):
                // running over is information, not a failure. The run is still
                // recorded, and an alarm pushes people to stop thinking.
                .foregroundStyle(clock.isOverBudget
                    ? PyLadderPalette.streak : PyLadderPalette.subtle)
            if workspace.exercise.hasTimeLimit {
                Text("/ \(ExerciseClock.budget(workspace.exercise.timeLimitSeconds))")
                    .font(.system(size: 12, weight: .medium, design: .monospaced))
                    .foregroundStyle(PyLadderPalette.subtle.opacity(0.5))
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
    }
}
