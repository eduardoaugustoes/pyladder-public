"""Read the Hack typechecker's text report (engine item E8).

``hh_server --check <root>`` (the check ``hh_client`` asks a server for, run
once and with no daemon left behind) prints each error as a header line, the
message ending in its phase and code, then indented pairs naming where a type
came from; a blank line ends it. Captured on HHVM 6.33.0-dev::

    File "/tmp/pyladder.ab12/root/answer.hack", line 2, characters 10-11:
    Invalid return type (Typing[4110])
      File "/tmp/pyladder.ab12/root/answer.hack", line 1, characters 21-26:
      Expected `string`
      File "/tmp/pyladder.ab12/root/answer.hack", line 1, characters 12-14:
      But got `int`

A clean root prints ``No errors!``. Paths come back relative to the root.
"""

from __future__ import annotations

import re

from pyladder_sidecar.plugins.base import TypecheckError

HEADER = re.compile(r'^(?P<indent>\s*)File "(?P<path>[^"]+)", line (?P<line>\d+), '
                    r"characters (?P<start>\d+)-\d+:$")
CODE = re.compile(r"\s*\((?P<phase>[A-Za-z]+)\[(?P<code>\d+)\]\)$")
NO_ERRORS = "No errors!"


def relative(path: str) -> str:
    """``path`` below the exercise's ``root/`` folder."""
    return path.split("/root/", 1)[1] if "/root/" in path else path


def parse(report: str) -> tuple[TypecheckError, ...] | None:
    """Every error in ``report``; ``()`` for ``No errors!``; ``None`` if it is neither."""
    lines = report.splitlines()
    if any(line.strip() == NO_ERRORS for line in lines):
        return ()
    errors: list[TypecheckError] = []
    index = 0
    while index < len(lines):
        header = HEADER.match(lines[index])
        if header is None or header["indent"]:
            index += 1
            continue
        message_lines = []
        index += 1
        code = None
        while index < len(lines) and code is None:
            code = CODE.search(lines[index])
            message_lines.append(CODE.sub("", lines[index]) if code else lines[index])
            index += 1
        if code is None:
            return None
        reasons = []
        while index + 1 < len(lines):
            where = HEADER.match(lines[index])
            if where is None or not where["indent"]:
                break
            reasons.append((relative(where["path"]), int(where["line"]), int(where["start"]),
                            lines[index + 1].strip()))
            index += 2
        errors.append(TypecheckError(
            phase=code["phase"], code=int(code["code"]),
            message=" ".join(line.strip() for line in message_lines),
            file=relative(header["path"]), line=int(header["line"]),
            column=int(header["start"]), reasons=tuple(reasons),
        ))
    return tuple(errors) if errors else None


def render(error: TypecheckError) -> str:
    """One error the way ``hh_client`` lays it out: code, place, then each reason."""
    lines = [f"{error.phase}[{error.code}] {error.message}",
             f"{error.file}:{error.line}:{error.column}"]
    lines += [f"-> {message} ({path}:{line}:{column})"
              for path, line, column, message in error.reasons]
    return "\n".join(lines)
