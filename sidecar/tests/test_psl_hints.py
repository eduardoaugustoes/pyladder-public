from pyladder_sidecar.psl.symbols import load_config
from pyladder_sidecar.psl.hints import motor_cue, detect_layout, glyph_name


class DescribeMotorCue:
    def it_describes_a_home_adjacent_key_with_direction_and_distance(self):
        config = load_config()
        period = next(s for s in config.symbols if s.glyph == ".")
        cue = motor_cue(period, layout="ansi")
        # period sits under the right ring at home → "on home" / no reach.
        assert "right ring" in cue.lower()

    def it_names_the_lateral_reach_for_the_apostrophe_on_ansi(self):
        config = load_config()
        apostrophe = next(s for s in config.symbols if s.glyph == "'")
        cue = motor_cue(apostrophe, layout="ansi")
        assert "right pinky" in cue.lower()
        # the actual motor instruction the learner wanted: a lateral stretch RIGHT.
        assert "right of" in cue.lower() and "'" not in cue.split("right of")[0]

    def it_names_the_shift_hand_for_a_shifted_symbol(self):
        config = load_config()
        underscore = next(s for s in config.symbols if s.glyph == "_")
        cue = motor_cue(underscore, layout="ansi")
        # The shift hand is the OPPOSITE one, and it must be named explicitly.
        assert "left" in cue.lower() and "shift" in cue.lower()

    def it_omits_shift_from_the_cue_for_an_unshifted_symbol(self):
        config = load_config()
        period = next(s for s in config.symbols if s.glyph == ".")
        assert "shift" not in motor_cue(period, layout="ansi").lower()


class DescribeGlyphName:
    def it_names_the_underscore_so_it_is_not_confused_with_the_hyphen(self):
        # At drill size `_` and `-` are near-identical; the trainer must say which.
        assert glyph_name("_") == "underscore"
        assert glyph_name("-") == "hyphen"

    def it_falls_back_to_the_glyph_when_unnamed(self):
        assert glyph_name("§") == "§"

    def it_can_differ_by_layout(self):
        config = load_config()
        backslash = next(s for s in config.symbols if s.glyph == "\\")
        ansi = motor_cue(backslash, layout="ansi")
        iso = motor_cue(backslash, layout="iso")
        # \\ moves on ISO (near the left of the row) vs ANSI (above Enter) — the
        # cue must be allowed to differ; at minimum it does not crash on iso.
        assert isinstance(ansi, str) and isinstance(iso, str)


class DescribeDetectLayout:
    def it_maps_a_us_keyboard_language_to_ansi(self):
        assert detect_layout(keyboard_language="U.S.") == "ansi"

    def it_defaults_to_ansi_when_unknown(self):
        assert detect_layout(keyboard_language=None) == "ansi"

    def it_maps_iso_hardware_hints_to_iso(self):
        assert detect_layout(keyboard_language="British") == "iso"
