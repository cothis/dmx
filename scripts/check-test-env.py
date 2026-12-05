#!/usr/bin/env python3
"""Fail when a test script points DMX_HOME at a throwaway directory, runs the docker CLI, and never sets DOCKER_HOST.

Without DOCKER_HOST the docker CLI uses its current context, which is the maintainer's installed dmx
engine: it wakes that engine and runs the test's containers in it (2026-11-20). Scripts that only talk to
$DMX_HOME/docker.sock themselves never run the CLI, so they need no DOCKER_HOST.

usage: check-test-env.py [file ...]   (default: scripts/test-*.py and scripts/benchmark.py)
       check-test-env.py --selftest    prove the rule fails on the old violation
"""
import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# DMX_HOME assigned (keyword, dict key, subscript or update) rather than only read.
SETS_HOME = re.compile(r"""\bDMX_HOME\s*=(?!=)|["']DMX_HOME["']\s*:|\[\s*["']DMX_HOME["']\s*\]\s*=(?!=)""")
# The docker CLI executed: a DOCKER constant for its binary, or "docker" as the program name.
RUNS_DOCKER = re.compile(r"""\bDOCKER\s*=|bin/docker|\[\s*["']docker["']\s*,|\(\s*["']docker["']\s*,""")


def code_only(source: str) -> str:
    """Source without comments and docstrings, so prose cannot satisfy or trip the rule."""
    skip = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and ast.get_docstring(node, clean=False) is not None:
            first = node.body[0]
            skip.update(range(first.lineno, first.end_lineno + 1))
    lines = source.splitlines()
    for number in skip:
        lines[number - 1] = ""
    kept = "\n".join(lines) + "\n"
    rows = kept.splitlines()
    for token in tokenize.generate_tokens(io.StringIO(kept).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start[0] - 1, token.start[1]
            rows[row] = rows[row][:col]
    return "\n".join(rows)


def problem(source: str):
    code = code_only(source)
    if SETS_HOME.search(code) and RUNS_DOCKER.search(code) and "DOCKER_HOST" not in code:
        return "sets DMX_HOME and runs the docker CLI but never sets DOCKER_HOST"
    return None


def selftest() -> int:
    bad = 'ENV = {**os.environ, "DMX_HOME": str(HOME)}\nDOCKER = str(USER / "bin" / "docker")\nsubprocess.run([DOCKER, "ps"], env=ENV)\n'
    good = bad.replace('str(HOME)}', 'str(HOME), "DOCKER_HOST": "unix://x"}')
    prose = '"""sets DMX_HOME=x, see bin/docker"""\nimport os\n# DMX_HOME= ["docker",\n'
    reads_only = 'GUEST = Path(os.environ.get("DMX_HOME")) / "guest"\nDOCKER = "bin/docker"\n'
    cases = [("old violation fails", problem(bad) is not None), ("DOCKER_HOST fixes it", problem(good) is None),
             ("docstring and comment prose ignored", problem(prose) is None), ("reading DMX_HOME is not setting it", problem(reads_only) is None)]
    failed = [name for name, ok in cases if not ok]
    for name, ok in cases:
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    return 1 if failed else 0


def main(argv) -> int:
    if argv[1:] == ["--selftest"]:
        return selftest()
    files = [Path(a) for a in argv[1:]] or sorted(ROOT.glob("scripts/test-*.py")) + [ROOT / "scripts/benchmark.py"]
    bad = 0
    for file in files:
        message = problem(file.read_text())
        if message:
            bad += 1
            print(f"check-test-env: {file}: {message}. Set DOCKER_HOST=unix://$DMX_HOME/docker.sock in the child env.", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
