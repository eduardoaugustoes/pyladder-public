from pyladder_sidecar.psl.symbols import load_config


class DescribePslConfig:
    def it_loads_every_symbol_with_a_tier_and_finger(self):
        config = load_config()
        glyphs = {s.glyph for s in config.symbols}
        assert {".", ",", "_", "(", ")", ":"} <= glyphs
        underscore = next(s for s in config.symbols if s.glyph == "_")
        assert underscore.tier == 3 and underscore.needs_shift is True

    def it_gives_each_stage_a_gate_falling_back_to_defaults(self):
        config = load_config()
        stage_one = next(s for s in config.stages if s.index == 1)
        assert stage_one.gate.min_accuracy == 0.95
        assert stage_one.symbols == [".", ","]

    def it_carries_the_bigram_payload(self):
        config = load_config()
        assert "->" in config.bigrams and "self." in config.bigrams
