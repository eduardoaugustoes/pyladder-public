"""The Hack runtime (engine items E7, E8): hhvm and the typechecker in a warm container.

HHVM ships only as an amd64 Linux image, so every Hack grade runs inside one
long-lived container of ``hhvm/hhvm:nightly`` pinned by digest (HHVM
6.33.0-dev). A cold ``docker run`` costs a container start on every answer;
the warm one costs a ``docker exec`` (about 0.1 s on OrbStack) plus hhvm's
own start (about 1.2 s under amd64 emulation, measured).

One answer is one ``docker exec``: the parent streams a tar of the run folder
on stdin, a shell script unpacks it into a fresh folder, runs the typechecker
(when the atom asks for it) and hhvm under ``timeout`` and ``ulimit``, then
streams back a tar of what they wrote. Nothing is mounted, so the container
sees no host file, and it has no network.

The run folder::

    payload.json      checks (for their text), fixtures, collect_all, scratch
    runner.hack       ``runner.hack`` with the atom's setup and checks filled in
    root/.hhconfig    the exercise's own typechecker settings (E8)
    root/answer.hack  the learner's answer
    root/<files>      the atom's fixture files
    query.args        an ``hh-query`` answer's ``hh_client`` arguments, one per line
    reference.args    the grader's own query, the same way

A query (E8 ``hh-query``) runs ``hh_client`` in ``root/`` with no shell
between the learner and it: each argument is read into ``"$@"``. The client
starts a typechecker server for the root; it is stopped once the queries
are done, and again on exit if a query was killed, so no server outlives
the answer.

The typechecker reads ``root/`` only, so the runner never reaches it. The
grader's ``docker`` is ``PYLADDER_DOCKER`` or the first on ``PATH``.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
from pathlib import Path
from typing import Any

from pyladder_sidecar.plugins.base import (
    HackRun,
    HackVerdict,
    QueryOutput,
    RunPayload,
    RuntimeUnavailable,
    RunVerdict,
)
from pyladder_sidecar.plugins.hack import typecheck
from pyladder_sidecar.timing import ROUNDS

#: The reference image (owner decision Q4): HHVM 6.33.0-dev, by digest, so a
#: retagged ``nightly`` can never change a grade.
IMAGE_DIGEST = "sha256:54683d5ca43b8bb3ca5ffd52cb5814e7dfad8ab5bb3eef9e7f9293aa1e728536"
IMAGE = f"hhvm/hhvm@{IMAGE_DIGEST}"
CONTAINER = "pyladder-hhvm-" + IMAGE_DIGEST.removeprefix("sha256:")[:12]
#: What ``docker run`` gives the warm container: amd64 (the only HHVM build),
#: no network, bounded memory and processes. It idles until an exec arrives.
#: ``--init`` puts a reaper at PID 1: each ``hh_server --check`` leaves its
#: workers behind, and with ``sleep`` as PID 1 they stayed zombies until the
#: PID limit refused every exec (about 70 typechecks).
CONTAINER_FLAGS = (
    "--init",
    "--platform", "linux/amd64",
    "--network", "none",
    "--memory", "2g",
    "--pids-limit", "512",
    "--label", "pyladder=hack-runtime",
)

RUNNER = Path(__file__).with_name("runner.hack")
SETUP_MARKER = "/*PYLADDER_SETUP*/"
CHECKS_MARKER = "/*PYLADDER_CHECKS*/"
TIMING_MARKER = "/*PYLADDER_TIMING*/"
ANSWER = "answer.hack"
ROOT = "root/"

#: hhvm's own wall clock and CPU, inside the container. The parent's timeout
#: is longer, so the container's ``timeout`` is the one that fires and nothing
#: is left running.
RUN_WALL_CLOCK_SECONDS = 8
CPU_SECONDS = 5
TYPECHECK_WALL_CLOCK_SECONDS = 30
#: One ``hh_client`` query, server start included (about 2.1 s cold, 0.1 s
#: warm, measured on 6.33).
QUERY_WALL_CLOCK_SECONDS = 30
EXEC_TIMEOUT_SECONDS = (RUN_WALL_CLOCK_SECONDS + TYPECHECK_WALL_CLOCK_SECONDS
                        + 2 * QUERY_WALL_CLOCK_SECONDS + 20)
MEMORY_LIMIT = "512M"
#: Fixed hhvm settings: a bounded heap, and no JIT (it costs start-up time
#: and changes no result for a run this short).
HHVM_FLAGS = ("-d", f"memory_limit={MEMORY_LIMIT}", "-d", "hhvm.jit=0")
#: hhvm's exit code when a limit killed it: ``timeout -s KILL`` (SIGKILL, 137)
#: or ``ulimit -t`` (SIGXCPU, 152).
KILLED = (137, 152)
#: What a learner's output may add to a verdict, as with PHP.
OUTPUT_LIMIT = 16 * 1024

#: The per-atom ``-v`` settings an atom may ask for (E7), each with the values
#: it may take. Only settings whose effect was run on 6.33: coeffect
#: enforcement for ``pure`` contexts (0 off, 1 warns, 2 throws
#: ``CoeffectViolationException``).
ALLOWED_FLAGS: dict[str, tuple[str, ...]] = {
    "Eval.CoeffectEnforcementLevels.pure": ("0", "1", "2"),
}

#: Unpack, typecheck when asked, run, and send back what was written.
#: ``--max-procs 1``: one answer is a file or two, and each extra typechecker
#: worker is another amd64 process to emulate. One worker printed the same
#: report as the default on every Hack test and hh-typecheck atom; it costs
#: about 0.15 s more alone, and is 3x faster when grades run in parallel.
SCRIPT = f"""
set -u
d=$(mktemp -d /tmp/pyladder.XXXXXX) || exit 90
trap 'if [ -f "$d/query.args" ]; then hh_client stop "$d/root" > /dev/null 2>&1; fi; rm -rf "$d"' EXIT
tar -x -C "$d" || exit 91
cd "$d"
for q in query reference; do
  if [ -f $q.args ]; then
    (cd root && set -- && while IFS= read -r a; do set -- "$@" "$a"; done < ../$q.args
     timeout -s KILL {QUERY_WALL_CLOCK_SECONDS} hh_client "$@" > ../$q.out 2> /dev/null
     echo $? > ../$q.code)
  fi
done
if [ -f query.args ]; then
  hh_client stop root > /dev/null 2>&1
  rm -f query.args
fi
if [ -f query-only ]; then
  tar -cf - $(ls query.out query.code reference.out reference.code 2> /dev/null)
  exit 0
fi
if [ -f typecheck ]; then
  (cd root && timeout -s KILL {TYPECHECK_WALL_CLOCK_SECONDS} hh_server --check . --max-procs 1 > ../typecheck.out 2> /dev/null)
  echo $? > typecheck.code
  if [ -f stop-on-errors ] && [ "$(cat typecheck.code)" != 0 ]; then
    tar -cf - $(ls typecheck.out typecheck.code query.out query.code 2> /dev/null)
    exit 0
  fi
fi
(ulimit -t {CPU_SECONDS}; exec timeout -s KILL {RUN_WALL_CLOCK_SECONDS} hhvm "$@" runner.hack) > out.txt 2> err.txt
echo $? > code
tar -cf - $(ls out.txt err.txt code verdict.json typecheck.out typecheck.code query.out \
  query.code 2> /dev/null)
"""

FATAL = re.compile(r"^Fatal error: (?P<message>.*?) in (?P<path>\S+?)(?: on line |:)(?P<line>\d+)",
                   re.MULTILINE)


def find_docker() -> str | None:
    """The grader's ``docker``: ``PYLADDER_DOCKER`` if set, else the first on ``PATH``."""
    named = os.environ.get("PYLADDER_DOCKER")
    if named:
        return named
    return shutil.which("docker")


def flag_problems(flags: Any) -> list[str]:
    """Why ``run_spec.hhvm_flags`` cannot be used; [] when every flag is allowed."""
    if not isinstance(flags, dict):
        return ["run_spec.hhvm_flags must map a setting to its value"]
    problems = []
    for key, value in flags.items():
        if key not in ALLOWED_FLAGS:
            problems.append(f"hhvm flag {key!r} is not allow-listed ({sorted(ALLOWED_FLAGS)})")
        elif str(value) not in ALLOWED_FLAGS[key]:
            problems.append(f"hhvm flag {key!r} takes {list(ALLOWED_FLAGS[key])}, not {value!r}")
    return problems


def outside_root(path: str) -> bool:
    """Would fixture ``path`` land outside ``root/``, or replace the answer or config?"""
    parts = Path(path).parts
    return (not path or Path(path).is_absolute() or ".." in parts or not parts
            or path in (ANSWER, ".hhconfig"))


def statement(code: str) -> str:
    """One check as a statement: a missing ``;`` is added, as PHP's runner does."""
    code = code.strip()
    return code if code.endswith((";", "}")) else code + ";"


def runner_source(payload: RunPayload) -> str:
    """``runner.hack`` with the atom's setup and checks in place of its markers."""
    checks = []
    for ordinal, check in enumerate(payload.checks):
        checks.append(
            "  try {\n"
            f"    {statement(check)}\n"
            f"    $pyladder_results[] = dict['ordinal' => {ordinal}, 'passed' => true];\n"
            "  } catch (\\Throwable $pyladder_error) {\n"
            "    if (!$pyladder_collect_all) {\n"
            f"      Pyladder::write(Pyladder::failed($pyladder_checks[{ordinal}], $pyladder_error));\n"
            "      return;\n"
            "    }\n"
            f"    $pyladder_results[] = dict['ordinal' => {ordinal}, 'passed' => false];\n"
            "  }\n"
        )
    template = RUNNER.read_text()
    return (template.replace(SETUP_MARKER, "\n".join(payload.setup))
            .replace(CHECKS_MARKER, "".join(checks))
            .replace(TIMING_MARKER, timing_block(payload.timing)))


def timing_block(timing: tuple[str, str] | None) -> str:
    """The E17 block: ``new`` then ``old``, timed in turn, each round's seconds kept.

    Empty for an untimed atom, so its runner is the one it always was. Never
    reached on the APPLY path, which returns after its checks.
    """
    if timing is None:
        return ""
    rounds = "".join(
        f"      $pyladder_side = '{side}';\n"
        "      $pyladder_started = \\microtime(true);\n"
        f"      {statement(code)}\n"
        f"      $pyladder_timing['{side}'][] = \\microtime(true) - $pyladder_started;\n"
        for side, code in zip(("new", "old"), timing, strict=True)
    )
    return (
        "Pyladder::stage('timing', 'the program exited while it was being timed');\n"
        "  $pyladder_timing = dict['new' => vec[], 'old' => vec[]];\n"
        "  $pyladder_side = 'new';\n"
        "  try {\n"
        f"    for ($pyladder_round = 0; $pyladder_round < {ROUNDS}; $pyladder_round++) {{\n"
        f"{rounds}"
        "    }\n"
        "  } catch (\\Throwable $pyladder_error) {\n"
        "    Pyladder::write(dict['passed' => false, 'reason' => ($pyladder_side === 'new'\n"
        "      ? 'error while timing your version: '\n"
        "      : 'the atom is broken: its old version threw ').Pyladder::reason($pyladder_error)]);\n"
        "    return;\n"
        "  }\n"
        "  Pyladder::write(dict['passed' => true, 'timing' => $pyladder_timing]);\n"
        "  return;\n"
    )


def run_folder(job: HackRun) -> bytes:
    """The tar the container unpacks: runner, payload, and ``root/``."""
    payload = job.payload
    fixtures = [path for path, _ in payload.files if path.endswith((".hack", ".php"))]
    members: list[tuple[str, str]] = [
        ("payload.json", json.dumps({
            "checks": list(payload.checks),
            "fixtures": fixtures,
            "collect_all": payload.collect_all,
            "scratch": payload.scratch is not None,
        })),
        ("runner.hack", runner_source(payload)),
        (ROOT + ANSWER, payload.source),
        *((ROOT + path, content) for path, content in payload.files),
    ]
    if job.hhconfig is not None:
        members += [(ROOT + ".hhconfig", job.hhconfig), ("typecheck", "")]
        if job.stop_on_type_errors:
            members.append(("stop-on-errors", ""))
    for name, argv in (("query.args", job.query), ("reference.args", job.reference_query)):
        if argv:
            members.append((name, "".join(arg + "\n" for arg in argv)))
    if job.query_only:
        members = [(name, text) for name, text in members
                   if name not in ("typecheck", "stop-on-errors")] + [("query-only", "")]
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, text in members:
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def read_results(data: bytes) -> dict[str, str]:
    """The files the script sent back, by name."""
    found: dict[str, str] = {}
    if not data:
        return found
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            for member in archive.getmembers():
                handle = archive.extractfile(member)
                if handle is not None:
                    found[member.name] = handle.read().decode(errors="replace")
    except tarfile.TarError:
        return {}
    return found


def _docker(docker: str, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run([docker, *args], capture_output=True, text=True,
                          timeout=timeout, check=False)


def ensure_container(docker: str) -> None:
    """Start the warm container if it is not running; never stop or replace one.

    A container of that name that runs another image is refused: the grade
    would no longer come from the pinned HHVM. If another process started the
    container between the inspect and the ``docker run``, that container is
    checked like any other.
    """
    state = _docker(docker, "inspect", "-f", "{{.State.Running}} {{.Image}}", CONTAINER)
    if state.returncode != 0:
        started = _docker(docker, "run", "-d", "--name", CONTAINER, *CONTAINER_FLAGS,
                          IMAGE, "sleep", "infinity", timeout=600)
        if started.returncode == 0:
            return
        state = _docker(docker, "inspect", "-f", "{{.State.Running}} {{.Image}}", CONTAINER)
        if state.returncode != 0:
            raise RuntimeUnavailable(f"could not start {CONTAINER}: {started.stderr.strip()}")
    running, image = (state.stdout.split() + ["", ""])[:2]
    pinned = _docker(docker, "image", "inspect", "-f", "{{.Id}}", IMAGE).stdout.strip()
    if image != pinned:
        raise RuntimeUnavailable(f"container {CONTAINER} runs image {image}, not the pinned {IMAGE}")
    if running != "true":
        restarted = _docker(docker, "start", CONTAINER)
        if restarted.returncode != 0:
            raise RuntimeUnavailable(f"could not start {CONTAINER}: {restarted.stderr.strip()}")


#: The ``docker`` binaries whose warm container this process has checked. A
#: grade then costs one ``docker exec``, not three ``docker`` calls first. The
#: lock lets one thread check while the others wait, so parallel grades never
#: race to start the container.
_verified: set[str] = set()
_verified_lock = threading.Lock()


def _ready(docker: str) -> None:
    """:func:`ensure_container`, once per process for each ``docker``."""
    with _verified_lock:
        if docker not in _verified:
            ensure_container(docker)
            _verified.add(docker)


def _forget(docker: str) -> None:
    """Make the next :func:`_ready` check the container again."""
    with _verified_lock:
        _verified.discard(docker)


def exec_in_container(docker: str, job: HackRun) -> subprocess.CompletedProcess[bytes]:
    flags = [arg for key, value in job.flags for arg in ("-v", f"{key}={value}")]
    return subprocess.run(
        [docker, "exec", "-i", CONTAINER, "sh", "-c", SCRIPT, "hack-run", *HHVM_FLAGS, *flags],
        input=run_folder(job), capture_output=True, timeout=EXEC_TIMEOUT_SECONDS, check=False,
    )


def run(job: HackRun) -> HackVerdict:
    """Typecheck (when asked) and run one answer in the warm container."""
    docker = find_docker()
    if docker is None:
        raise RuntimeUnavailable("no docker to run hhvm with: set PYLADDER_DOCKER or put docker on PATH")
    refused = next((path for path, _ in job.payload.files if outside_root(path)), None)
    if refused is not None:
        return HackVerdict(run=RunVerdict(verdict={
            "passed": False,
            "reason": f"the atom is broken: file path {refused!r} must be relative, with no '..', "
                      f"and not {ANSWER} or .hhconfig",
        }))
    problems = flag_problems(dict(job.flags))
    if problems:
        return HackVerdict(run=RunVerdict(verdict={
            "passed": False, "reason": f"the atom is broken: {problems[0]}"}))
    try:
        _ready(docker)
        completed = exec_in_container(docker, job)
        if completed.returncode != 0:
            # The container may have stopped or been removed since it was
            # checked: check it again (pin included) and run the answer once more.
            _forget(docker)
            _ready(docker)
            completed = exec_in_container(docker, job)
    except FileNotFoundError as error:
        _forget(docker)
        raise RuntimeUnavailable(str(error)) from error
    except subprocess.TimeoutExpired:
        return HackVerdict(run=RunVerdict(verdict=None, timed_out=True))
    if completed.returncode != 0:
        _forget(docker)
        raise RuntimeUnavailable(
            f"docker exec failed ({completed.returncode}): "
            f"{completed.stderr.decode(errors='replace').strip()[:300]}")
    return verdict_from(read_results(completed.stdout), job)


def verdict_from(files: dict[str, str], job: HackRun) -> HackVerdict:
    """What the script sent back, as a :class:`HackVerdict`."""
    type_errors = None
    report = files.get("typecheck.out", "")
    if job.hhconfig is not None and "typecheck.code" in files:
        type_errors = typecheck.parse(report)
    query, reference = query_output(files, "query"), query_output(files, "reference")
    if "code" not in files:
        return HackVerdict(run=None, type_errors=type_errors, typecheck_output=report,
                           query=query, reference=reference)
    return HackVerdict(run=run_verdict(files, job.payload), type_errors=type_errors,
                       typecheck_output=report, query=query, reference=reference)


#: The run folder's root as ``hh_client`` prints it inside the container.
ROOT_PATH = re.compile(r"/tmp/pyladder\.[^/\s]+/root/")


def query_output(files: dict[str, str], name: str) -> QueryOutput | None:
    """What query ``name`` printed, paths relative to the root; ``None`` if it never ran."""
    code = files.get(f"{name}.code", "").strip()
    if not code.lstrip("-").isdigit():
        return None
    return QueryOutput(code=int(code), output=ROOT_PATH.sub("", files.get(f"{name}.out", "")))


def run_verdict(files: dict[str, str], payload: RunPayload) -> RunVerdict:
    """hhvm's run as a :class:`RunVerdict` in the Python verdict shape."""
    output = files.get("out.txt", "")[:OUTPUT_LIMIT]
    stderr = files.get("err.txt", "")
    exit_code = int(files.get("code", "0").strip() or 0)
    if exit_code in KILLED:
        return RunVerdict(verdict=None, output=output, timed_out=True, exit_code=exit_code)
    try:
        verdict = json.loads(files["verdict.json"]) if files.get("verdict.json") else None
    except json.JSONDecodeError:
        verdict = None
    fatal = FATAL.search(stderr)
    if not isinstance(verdict, dict):
        if fatal is not None:
            return RunVerdict(verdict={"passed": False, "reason": (
                "the atom is broken: its setup or checks do not compile: "
                f"{fatal['message']}")}, output=output)
        return RunVerdict(verdict=None, output=output + stderr, exit_code=exit_code or 1)
    stage = verdict.pop("stage", None)
    if stage is None:
        return RunVerdict(verdict=verdict, output=output)
    message = fatal["message"] if fatal is not None else ""
    if stage == "loading" and fatal is not None and fatal["path"].endswith("/" + ROOT + ANSWER):
        line = int(fatal["line"])
        lines = payload.source.splitlines()
        return RunVerdict(verdict={
            "passed": False,
            "reason": f"ParseError: {message}",
            "parse_error": {"kind": "ParseError", "msg": message, "lineno": line, "offset": None,
                            "text": lines[line - 1] if 0 < line <= len(lines) else None},
        }, output=output)
    if stage in ("fixtures", "loading"):
        return RunVerdict(verdict={"passed": False, "reason": (
            f"the atom is broken: a fixture file does not load: {message}" if stage == "fixtures"
            else f"the answer did not load: {message}")}, output=output)
    if fatal is not None:
        verdict["reason"] = f"Fatal error: {message}"
    if stage == "setup":
        verdict["reason"] = f"setup failed: {message}" if message else verdict["reason"]
    return RunVerdict(verdict=verdict, output=output)
