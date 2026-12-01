import SwiftUI
import PyLadderProject

/// Where a run's output appears, as it happens.
///
/// Plain text, not the code editor: this is a transcript to read, not a
/// document to edit, and giving it an editor's affordances would invite editing
/// something that will be overwritten by the next run.
struct RunOutputPane: View {
    let run: RunSession
    let onClose: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider().overlay(Color.white.opacity(0.05))
            transcript
        }
        .background(Color.black.opacity(0.22))
    }

    private var header: some View {
        HStack(spacing: 10) {
            statusDot
            Text(statusText)
                .font(.system(size: 11, weight: .semibold, design: .rounded))
                .foregroundStyle(PyLadderPalette.title)

            Spacer()

            if run.state.isRunning {
                // A run that cannot be stopped is a trap, so Stop is present
                // for exactly as long as there is something to stop.
                Button("Stop") { run.stop() }
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundStyle(PyLadderPalette.fail)
                    .buttonStyle(.plain)
            }
            Button { onClose() } label: { Image(systemName: "xmark") }
                .buttonStyle(.plain)
                .foregroundStyle(PyLadderPalette.subtle)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }

    private var transcript: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    ForEach(run.output) { line in
                        Text(line.text)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(line.isError
                                ? PyLadderPalette.fail : PyLadderPalette.title.opacity(0.85))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .id(line.id)
                    }
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
            }
            .onChange(of: run.output.count) {
                // Follow the tail, which is where a traceback lands.
                if let last = run.output.last {
                    proxy.scrollTo(last.id, anchor: .bottom)
                }
            }
        }
    }

    private var statusDot: some View {
        Circle()
            .fill(statusColor)
            .frame(width: 7, height: 7)
    }

    private var statusColor: Color {
        switch run.state {
        case .idle: PyLadderPalette.subtle
        case .running: PyLadderPalette.streak
        case .finished(let code): code == 0 ? PyLadderPalette.pass : PyLadderPalette.fail
        case .failedToStart: PyLadderPalette.fail
        }
    }

    private var statusText: String {
        switch run.state {
        case .idle:
            "No run yet"
        case .running(let command):
            command
        case .finished(let code):
            code == 0 ? "Passed" : "Exited with code \(code)"
        case .failedToStart(let reason):
            "Couldn't start — \(reason)"
        }
    }
}
