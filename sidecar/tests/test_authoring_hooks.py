"""atomctl's authoring checks go through each language's plug-in (constraint C9).

``leak_score``, ``promise_gap`` and the complexity check used to be Python
regexes inside ``tools/atomctl.py``. They moved behind
``plugins.authoring(<id>)``. Python's results are pinned for every atom in
``tests/goldens/authoring.json``, recorded from atomctl BEFORE the move; PHP's
hooks are pinned by the cases below.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from test_goldens import _compare

from pyladder_sidecar import plugins
from pyladder_sidecar.plugins.base import AuthoringHooks

REPO = Path(__file__).resolve().parents[2]


def load_atomctl() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hooks_atomctl", REPO / "sidecar" / "tools" / "atomctl.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_authoring(atomctl: ModuleType) -> dict[str, Any]:
    atoms = json.loads((REPO / "curriculum" / "atoms-live.json").read_text(encoding="utf-8"))
    golden: dict[str, Any] = {}
    for atom in atoms:
        score, reasons = atomctl.leak_score(atom)
        clean, gaps = atomctl.promise_gap(atom)
        golden[str(atom["id"])] = {
            "leak": score, "leak_reasons": reasons,
            "promises_kept": clean, "promise_gaps": gaps,
            "complexity_problems": atomctl.complexity_problems(atom.get("complexity")),
        }
    return golden


class DescribeTheRegistry:
    def it_has_authoring_hooks_for_every_plugin(self):
        assert set(plugins.AUTHORING) == set(plugins.REGISTRY)

    @pytest.mark.parametrize("language_id", sorted(plugins.REGISTRY))
    def it_satisfies_the_protocol(self, language_id):
        hooks = plugins.authoring(language_id)
        assert isinstance(hooks, AuthoringHooks)
        assert hooks.id == language_id


class DescribePython:
    def it_scores_every_atom_exactly_as_atomctl_did_before_the_move(self, request):
        _compare(request, "authoring.json", build_authoring(load_atomctl()))

    def it_still_catches_the_a451_promise(self):
        atom = {
            "prompt_template": "Given UNITS keyed in lowercase, write {name}(u).",
            "run_spec": {"asserts": ["assert {name}('kb') == 1024"]},
            "example": {"correct": "UNITS = {'kb': 1024}\ndef f(u):\n    return UNITS[u]"},
        }
        clean, gaps = plugins.authoring("python").promise_gap(atom)
        assert not clean
        assert gaps[0].startswith("UNITS: prompt calls it GIVEN")

    def it_accepts_the_promise_when_the_preamble_defines_the_name(self):
        atom = {
            "prompt_template": "Given UNITS keyed in lowercase, write {name}(u).",
            "run_spec": {"asserts": ["UNITS = {'kb': 1024}", "assert {name}('kb') == 1024"]},
            "example": {"correct": "UNITS = {'kb': 1024}\ndef f(u):\n    return UNITS[u]"},
        }
        assert plugins.authoring("python").promise_gap(atom) == (True, [])


class DescribePhp:
    hooks = plugins.authoring("php")

    def it_scores_a_goal_only_prompt_zero(self):
        atom = {"prompt_template": "Write {name}() returning the sum of two integers."}
        assert self.hooks.leak_score(atom) == (0, [])

    def it_scores_the_php_ways_of_handing_over_the_mechanism(self):
        atom = {"prompt_template": "Add #[Override] and call parent::__construct() and $this->total = 0."}
        score, reasons = self.hooks.leak_score(atom)
        assert "names an attribute" in reasons
        assert "spells out the parent constructor call" in reasons
        assert "dictates the exact property assignment" in reasons
        assert score >= 25 + 18 + 10

    def it_counts_a_scaffolded_signature(self):
        atom = {"prompt_template": "Model the suits.",
                "run_spec": {"signature": "enum {name}: string", "setup": [], "checks": []}}
        assert "run_spec.signature scaffolds the mechanism" in self.hooks.leak_score(atom)[1]

    def it_catches_a_given_variable_nothing_defines(self):
        atom = {
            "prompt_template": "Given $rates keyed by currency, write {name}($code).",
            "run_spec": {"setup": [], "checks": ["assert({name}('EUR') === 1.1)"]},
            "example": {"correct": "$rates = ['EUR' => 1.1];\nfunction f($c) { global $rates; return $rates[$c]; }"},
        }
        clean, gaps = self.hooks.promise_gap(atom)
        assert not clean
        assert gaps[0].startswith("rates: prompt calls it GIVEN")

    def it_catches_a_given_constant_nothing_defines(self):
        atom = {
            "prompt_template": "Assume RATE is already defined; write {name}($x).",
            "run_spec": {"setup": [], "checks": ["assert({name}(2) === 4)"]},
            "example": {"correct": "const RATE = 2;\nfunction f($x) { return $x * RATE; }"},
        }
        assert not self.hooks.promise_gap(atom)[0]

    def it_accepts_the_promise_when_setup_supplies_the_name(self):
        atom = {
            "prompt_template": "Given $rates keyed by currency, write {name}($code).",
            "run_spec": {"setup": ["$rates = ['EUR' => 1.1];"],
                         "checks": ["assert({name}('EUR') === 1.1)"]},
            "example": {"correct": "$rates = ['EUR' => 1.1];\nfunction f($c) { global $rates; return $rates[$c]; }"},
        }
        assert self.hooks.promise_gap(atom) == (True, [])

    def it_ignores_a_comparison_that_looks_like_an_assignment(self):
        atom = {
            "prompt_template": "Given a list, write {name}.",
            "example": {"correct": "$list == [];"},
        }
        assert self.hooks.promise_gap(atom) == (True, [])

    def it_validates_complexity_with_the_shared_validator(self):
        assert self.hooks.complexity_problems({"sizes": {}}) == plugins.authoring(
            "python").complexity_problems({"sizes": {}})


class DescribeAtomctlDispatch:
    def it_uses_the_named_languages_hooks(self):
        atomctl = load_atomctl()
        atom = {"prompt_template": "Call parent::__construct() first."}
        assert atomctl.leak_score(atom) == plugins.authoring("python").leak_score(atom)
        atomctl.main(["--language", "php", "promises"])
        assert atomctl.PLUGIN == "php"
        assert atomctl.leak_score(atom) == plugins.authoring("php").leak_score(atom)
