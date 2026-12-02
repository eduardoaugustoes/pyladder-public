"""Briefing tools judge each language by its own plug-in and its own hosts (C9).

``validate_concepts`` parses briefing code with ``plugin.parse_check`` and
checks the source link against the language's ``trusted_hosts``;
``verify_briefings`` runs a non-Python block through the plug-in's runner.
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar.languages import resolve

REPO = Path(__file__).resolve().parents[2]
needs_php = pytest.mark.skipif(shutil.which("php") is None, reason="php is not installed")


def load_tool(name: str, language: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{language}_{name}", REPO / "sidecar" / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if language != "python":
        module._use(resolve(language))
    return module


def concept(code: str, url: str) -> dict:
    return {
        "key": "demo", "title": "Demo", "atoms": [1],
        "entry": {
            "headline": "h", "why": "w", "source": {"url": url},
            "sections": [{"heading": "Example", "code": code}],
            "questions": [{"q": "q?", "options": ["aa", "bb"], "why": ["x", "y"], "answer": 0}],
        },
        "mastery": {"headline": "m", "earned": "e"},
    }


def problems(language: str, code: str, url: str) -> list[str]:
    validate = load_tool("validate_concepts", language)
    return validate.check([concept(code, url)], {1: {}}, {})


class DescribeValidateConcepts:
    def it_parses_php_briefing_code_as_php(self):
        assert problems("php", "$total = array_sum([1, 2]);", "https://www.php.net/array_sum") == []

    def it_rejects_php_code_that_does_not_parse_with_the_php_reason(self):
        found = problems("php", "$total = ;", "https://www.php.net/array_sum")
        assert found == ["demo: section 'Example' code does not parse (unexpected '=')"]

    def it_still_parses_python_briefings_as_python(self):
        assert problems("python", "total = sum([1, 2])", "https://docs.python.org/3/") == []
        assert any("does not parse" in p for p in problems("python", "$total = 1;", "https://docs.python.org/3/"))

    @pytest.mark.parametrize("url", [
        "https://www.php.net/manual/en/function.array-sum.php",
        "https://php.net/array_sum",
        "https://docs.hhvm.com/hack/",
        "https://github.com/hhvm/hsl",
        "https://hhvm.com/blog/2017/09/18/the-future-of-hhvm.html",
    ])
    def it_trusts_the_php_hosts(self, url):
        assert problems("php", "$x = 1;", url) == []

    @pytest.mark.parametrize("url", [
        "https://docs.python.org/3/library/functions.html",
        "https://github.com/someone/else",
        "https://github.com/hhvmx/hsl",
        "https://evil.example/?php.net",
        "ftp://www.php.net/manual",
    ])
    def it_refuses_every_other_host(self, url):
        assert problems("php", "$x = 1;", url) == [f"demo: source url is not a trusted docs host: {url!r}"]


@needs_php
class DescribeVerifyBriefings:
    def it_runs_a_php_block_through_the_php_runner(self):
        verify = load_tool("verify_briefings", "php")
        assert verify.grade_block("$x = [1, 2];\nassert(count($x) === 2);") == ("verified", "")

    def it_calls_a_failing_php_assertion_broken(self):
        grade, detail = load_tool("verify_briefings", "php").grade_block("assert(1 === 2);")
        assert grade == "broken"
        assert "AssertionError" in detail

    def it_calls_a_php_block_without_assertions_inert(self):
        assert load_tool("verify_briefings", "php").grade_block("$x = 1;")[0] == "inert"

    def it_runs_setup_before_the_block(self):
        verify = load_tool("verify_briefings", "php")
        assert verify.grade_block("assert(double(2) === 4);", "function double($n) { return $n * 2; }")[0] == "verified"

    def it_verifies_every_block_of_the_real_php_curriculum(self, verified_briefings):
        report = verified_briefings("php")
        assert report["total"] > 0
        assert report["counts"]["verified"] == report["total"], report["counts"]
