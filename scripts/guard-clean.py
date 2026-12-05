#!/usr/bin/env python3
"""Stop `rm -rf .build` / `make clean` while docs/PLAN.md or docs/HANDOFF.md name preserved files inside .build.

Both documents point at records kept under .build (a qualification run, a rebuilt guest). Deleting .build
wipes them for good (2026-11-04). Regenerable output is not counted. Nothing named and present: no output.
Re-run with DMX_CLEAN_OK=1 after checking each listed path (still wanted? copied out? the document updated?).

usage: guard-clean.py            (make clean: checks the environment)
       guard-clean.py --hook     (Claude Code PreToolUse hook: JSON on stdin; exit 2 blocks the command)
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ("docs/PLAN.md", "docs/HANDOFF.md")
# Rebuilt by make or by the checks; never a record worth keeping.
REGENERABLE = {"release", "debug", "dmx.app", "formal-check", "formal-timing", "dist", "checkouts", "repositories",
               "workspace-state.json", "artifacts", "plugins", "manifest.pif", "CACHEDIR.TAG", "out", "signed"}
NAMED = re.compile(r"\.build/([A-Za-z0-9][\w.-]*)")


def preserved(root: Path = ROOT):
    """Existing top-level entries of .build that the documents name and that are not regenerable."""
    found = {}
    for doc in DOCS:
        path = root / doc
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for name in NAMED.findall(line):
                if name not in REGENERABLE and (root / ".build" / name).exists():
                    found.setdefault(name, f"{doc}:{number}")
    return found


def message(found) -> str:
    rows = "\n".join(f"  .build/{name}  (named at {where})" for name, where in sorted(found.items()))
    return ("guard-clean: PLAN/HANDOFF name files inside .build that deleting it would lose:\n" + rows +
            "\nCheck each one (still needed? copy it out, or update the document), then repeat the command with DMX_CLEAN_OK=1.")


def deletes_build_root(command: str, cwd: str) -> bool:
    """Whether a shell command line removes the .build directory itself (not a path inside it)."""
    root_build = os.path.realpath(ROOT / ".build")
    for part in re.split(r"&&|\|\||;|\||\n", command):
        try:
            words = shlex.split(part)
        except ValueError:
            continue
        while words and re.fullmatch(r"[A-Za-z_]\w*=.*", words[0]):
            words = words[1:]
        if not words or os.path.basename(words[0]) != "rm":
            continue
        flags = "".join(w for w in words[1:] if w.startswith("-") and not w.startswith("--"))
        if "r" not in flags.lower() and "--recursive" not in words:
            continue
        for target in (w for w in words[1:] if not w.startswith("-")):
            if os.path.realpath(os.path.join(cwd, os.path.expanduser(target))) == root_build:
                return True
    return False


def main(argv) -> int:
    if argv[1:] == ["--hook"]:
        try:
            event = json.load(sys.stdin)
            command = event["tool_input"]["command"]
            cwd = event.get("cwd") or os.getcwd()
        except (ValueError, KeyError, TypeError):
            return 0
        if "DMX_CLEAN_OK=1" in command or not deletes_build_root(command, cwd):
            return 0
        found = preserved()
        if found:
            print(message(found), file=sys.stderr)
            return 2
        return 0
    if os.environ.get("DMX_CLEAN_OK") == "1":
        return 0
    found = preserved()
    if found:
        print(message(found), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
