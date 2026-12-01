"""Layout-aware motor cues for PSL symbols.

Turns a symbol + a physical keyboard layout into the professional instruction
The learner asked for — not "reach from home" but the exact finger AND the
direction/distance of the reach relative to that finger's home key, plus the
shift-hand. The reach differs by physical layout (US-ANSI vs ISO), so the cue is
generated per layout rather than hardcoded.

Scope: US-ANSI (the common Mac board) + ISO (short left-shift, tall Enter, extra
key by left-shift). Detection maps the OS/hardware keyboard language to one of
these; a caller may override (a future Settings toggle)."""
from __future__ import annotations

from pyladder_sidecar.psl.symbols import Symbol

# Per-glyph reach geometry, ANSI as the base. Each entry: the finger's HOME key
# and a human reach phrase. ISO overrides only where the physical key moves.
# (Home-row anchors: right-pinky=; right-ring=L right-middle=K right-index=J.)
_ANSI_REACH: dict[str, str] = {
    ".": "down from L, bottom row",
    ",": "down from K, bottom row",
    "'": "one key right of ;",
    "[": "up-right from ;, top row",
    "]": "up-right from ;, one past [",
    "/": "down-right from ;, bottom row",
    "=": "up-right from ;, past ]",
    "-": "up-right from ;, left of =",
    "\\": "up-right from ;, above Enter",
    "_": "up-right from ;, left of =",
    ":": "on ; — no reach, shift only",
    '"': "one key right of ;",
    "+": "up-right from ;, past ]",
    "{": "up-right from ;, top row",
    "}": "up-right from ;, one past [",
    "(": "up from L, number row",
    ")": "up from ;, number row",
    "*": "up from K, number row",
    ";": "on ; — home key, no reach",
    "?": "down-right from ;, bottom row",
    ">": "down from L, bottom row",
    "<": "down from K, bottom row",
    "$": "up from F, number row",
    "&": "up from J, number row",
}

# The spoken name of each glyph. A trainer must NAME the symbol it is drilling —
# at drill size `_` and `-` are nearly indistinguishable, so the learner should
# never have to derive which one is meant from the key cap alone.
_GLYPH_NAME: dict[str, str] = {
    ".": "period", ",": "comma", "'": "apostrophe", '"': "double quote",
    "[": "left bracket", "]": "right bracket", "{": "left brace",
    "}": "right brace", "(": "left paren", ")": "right paren",
    "/": "slash", "\\": "backslash", "=": "equals", "-": "hyphen",
    "_": "underscore", ":": "colon", "+": "plus", "*": "asterisk",
    ";": "semicolon", "?": "question mark", ">": "greater-than",
    "<": "less-than", "$": "dollar sign", "&": "ampersand",
}

# ISO differs mainly for the keys near Enter / left-shift.
_ISO_OVERRIDE: dict[str, str] = {
    "\\": "right of LEFT shift, bottom row",
    "'": "one key right of ;",
}


def detect_layout(keyboard_language: str | None) -> str:
    """Map an OS/hardware keyboard language to a supported physical layout.
    Defaults to ANSI (the common Mac board) when unknown."""
    if not keyboard_language:
        return "ansi"
    iso_languages = {"British", "German", "French", "Spanish", "Italian", "ISO"}
    return "iso" if keyboard_language in iso_languages else "ansi"


def _finger_phrase(finger: str) -> str:
    parts = finger.split("-")
    return f"{parts[0]} {parts[1]}" if len(parts) == 2 else finger


def glyph_name(glyph: str) -> str:
    """The spoken name of a glyph, for naming the drill target out loud."""
    return _GLYPH_NAME.get(glyph, glyph)


def motor_cue(symbol: Symbol, layout: str = "ansi") -> str:
    """The full motor instruction, ordered the way the hand executes it: which
    finger, where it reaches, and (if shifted) which hand holds shift. E.g.
    "Right pinky up-right from ;, left of = · hold LEFT shift".

    The symbol's NAME is not repeated here — the caller renders it as the
    headline above this cue, so folding it in would say it twice."""
    reach = _ANSI_REACH.get(symbol.glyph, "reach from home")
    if layout == "iso" and symbol.glyph in _ISO_OVERRIDE:
        reach = _ISO_OVERRIDE[symbol.glyph]
    finger = _finger_phrase(symbol.finger).capitalize()
    parts = [f"{finger} {reach}"]
    if symbol.needs_shift:
        # Shift is held by the OPPOSITE-hand pinky so neither hand contorts.
        shift_hand = "LEFT" if symbol.finger.startswith("right") else "RIGHT"
        parts.append(f"hold {shift_hand} shift")
    return " · ".join(parts)
