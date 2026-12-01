import SwiftUI

/// A small theme-aware palette. Deep indigo/blue climb aesthetic; adapts to the
/// system appearance so it looks right in light and dark.
///
/// Lives in its own file, and is internal rather than private, because it is
/// the app's shared visual vocabulary: every screen must draw from the same
/// colors or the product stops looking like one product. When it was private to
/// a single view, the only way for a second screen to use it was to copy it —
/// and two copies of a palette drift apart the first time one is adjusted.
enum PyLadderPalette {
    static let accent = Color(red: 0.45, green: 0.58, blue: 1.0)
    static let accentDeep = Color(red: 0.32, green: 0.40, blue: 0.92)
    static let streak = Color(red: 1.0, green: 0.68, blue: 0.30)
    static let pass = Color(red: 0.36, green: 0.85, blue: 0.60)
    static let fail = Color(red: 0.98, green: 0.52, blue: 0.52)

    static let title = Color.primary
    static let subtle = Color.secondary

    static let bgTop = Color(nsColor: .windowBackgroundColor)
    static let bgBottom = Color(nsColor: .underPageBackgroundColor)
    static let card = Color(nsColor: .controlBackgroundColor).opacity(0.9)
    static let editorFill = Color(nsColor: .textBackgroundColor).opacity(0.7)
}
