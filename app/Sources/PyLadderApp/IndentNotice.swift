import SwiftUI

/// The brief "Tab → 4 spaces" toast.
///
/// It exists to *teach*, not to police: the file is already correct by the time
/// this appears, so the message is an explanation, not a problem report. That
/// is why it is a toast and not a warning — there is no error state, nothing to
/// acknowledge, and nothing for the user to fix.
///
/// Teaching is a thing you stop doing once it has landed, so it stays quiet
/// after a few appearances and rate-limits itself in between. A message shown
/// on all four hundred Tab presses of an afternoon is noise, and noise is what
/// makes people stop reading messages.
@MainActor
@Observable
final class IndentNotice {
    static let shared = IndentNotice()

    private(set) var isVisible = false

    /// How many times the rule is explained before the editor assumes it is
    /// known. It is the same one-sentence fact every time.
    private static let timesWorthSaying = 3
    /// Silence between appearances, so one burst of typing yields one toast.
    private static let quietPeriod: TimeInterval = 20

    private var timesShown = 0
    private var lastShown: Date?
    private var dismissal: Task<Void, Never>?

    init() {}

    /// Show the notice, unless it has already been said enough or too recently.
    func show() {
        guard timesShown < Self.timesWorthSaying else { return }
        if let lastShown, Date().timeIntervalSince(lastShown) < Self.quietPeriod {
            return
        }
        lastShown = Date()
        timesShown += 1
        isVisible = true

        dismissal?.cancel()
        dismissal = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2.4))
            guard !Task.isCancelled else { return }
            self?.isVisible = false
        }
    }
}

/// The toast itself: one sentence, no button, no icon that reads as an alarm.
struct IndentNoticeToast: View {
    @State private var notice = IndentNotice.shared

    var body: some View {
        if notice.isVisible {
            Text("Tab inserts 4 spaces — PEP 8")
                .font(.system(size: 12, weight: .medium, design: .rounded))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(.regularMaterial, in: Capsule())
                .overlay(Capsule().strokeBorder(.separator, lineWidth: 0.5))
                .shadow(color: .black.opacity(0.12), radius: 8, y: 2)
                .transition(.opacity.combined(with: .move(edge: .bottom)))
                .animation(.easeOut(duration: 0.18), value: notice.isVisible)
                .allowsHitTesting(false)
                .accessibilityLabel("Tab inserts four spaces, following PEP 8")
        }
    }
}
