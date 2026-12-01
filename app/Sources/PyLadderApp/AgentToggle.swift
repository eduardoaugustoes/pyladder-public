import SwiftUI
import PyLadderAgent

/// Switches the agent server on, and shows how to connect to it.
///
/// Deliberately a menu rather than a plain toggle: turning this on exposes the
/// open files to anything that can reach the port, so the control that does it
/// should also be the place that says what happened and hands over the exact
/// command — a feature nobody can connect to might as well not exist.
struct AgentToggle: View {
    let bridge: AgentBridge
    @State private var didCopy = false

    var body: some View {
        Menu {
            if bridge.isEnabled {
                if let command = bridge.connectCommand {
                    Button(didCopy ? "Copied" : "Copy connect command") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(command, forType: .string)
                        didCopy = true
                    }
                }
                if let endpoint = bridge.endpoint {
                    Text(endpoint)
                }
                Divider()
                Button("Turn off") { bridge.disable() }
            } else {
                // Says what switching it on means before it is switched on.
                Text("Lets Claude read and edit the files open here")
                Button("Turn on") { bridge.enable() }
            }

            if let error = bridge.lastError {
                Divider()
                Text(error)
            }
        } label: {
            Label(
                bridge.isEnabled ? "Agent on" : "Agent",
                systemImage: bridge.isEnabled ? "antenna.radiowaves.left.and.right" : "sparkles"
            )
            .font(.system(size: 12, weight: .semibold, design: .rounded))
            .foregroundStyle(bridge.isEnabled ? PyLadderPalette.pass : PyLadderPalette.subtle)
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .help(bridge.isEnabled
              ? "Claude can read and edit the open files"
              : "Let Claude work on the open files")
    }
}
