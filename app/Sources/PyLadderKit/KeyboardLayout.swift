import Foundation
#if canImport(Carbon)
import Carbon
#endif

/// Detects the physical keyboard layout family so the typing trainer can
/// generate layout-correct motor cues. Reports a coarse "keyboard language"
/// string (e.g. "U.S.", "British") that the sidecar maps to ANSI vs ISO.
///
/// Physical layout is what matters for finger reaches — NOT the software input
/// source (a US-ANSI Mac set to a "Canadian" input source still has physical US
/// key positions). We read the current keyboard input source's language as the
/// best available signal, defaulting to "U.S." (ANSI) which fits the common Mac
/// board. A future Settings override lets the user correct a wrong guess.
public enum KeyboardLayout {
    /// MUST run on the main thread: Carbon TIS APIs are main-thread-only.
    /// Calling this from a background actor (e.g. the SidecarClient actor) hangs
    /// the app — that was the Typing-drill "crash". Marked @MainActor so the
    /// compiler forbids the unsafe call site.
    @MainActor
    public static var currentLanguage: String {
        #if canImport(Carbon)
        guard let source = TISCopyCurrentKeyboardLayoutInputSource()?.takeRetainedValue()
        else { return "U.S." }
        if let langs = TISGetInputSourceProperty(source, kTISPropertyInputSourceLanguages) {
            let array = Unmanaged<CFArray>.fromOpaque(langs).takeUnretainedValue() as? [String]
            if let primary = array?.first {
                return mapLanguageCode(primary)
            }
        }
        if let idPtr = TISGetInputSourceProperty(source, kTISPropertyInputSourceID) {
            let id = Unmanaged<CFString>.fromOpaque(idPtr).takeUnretainedValue() as String
            return mapSourceID(id)
        }
        return "U.S."
        #else
        return "U.S."
        #endif
    }

    /// Map a BCP-47 language code to the coarse family the sidecar expects.
    /// ISO-physical locales (GB/DE/FR/ES/IT) → their names; everything else → US.
    static func mapLanguageCode(_ code: String) -> String {
        let iso: [String: String] = [
            "en-GB": "British", "de": "German", "fr": "French",
            "es": "Spanish", "it": "Italian",
        ]
        return iso[code] ?? "U.S."
    }

    static func mapSourceID(_ id: String) -> String {
        if id.contains("British") { return "British" }
        if id.contains("German") { return "German" }
        if id.contains("French") { return "French" }
        // Canadian / US / ABC / most others are physically ANSI.
        return "U.S."
    }
}
