#!/usr/bin/env python3
"""Fail when a model-to-code table names code that no longer exists.

Every formal/*/CORRESPONDENCE.md table row names its code in backticks:
  `path`                      the file exists
  `path::Name`                the file declares Name (Swift, Rust, C)
  `path::Type.member`         member is declared inside a body of Type (class, struct, extension, impl)
Line numbers (`path:120-140`) are rejected: they drift silently when code moves, which is how the
FD and RPC tables pointed at unrelated lines after v0.4.8. A row whose code column says
"no production statement" or starts with "Historical" may name no code.
This checks that the named code exists, not that it still behaves as the model says.
"""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECL = r'\b(?:func|var|let|class|struct|enum|actor|protocol|extension|case|typealias|init|fn|impl|trait|mod|const|static|type)\s+(?:mut\s+)?{}\b'
REF = re.compile(r'`([^`]+)`')


def bodies(lines, start):
    """Line span of the brace body that opens at or after `start`."""
    depth, opened = 0, False
    for i in range(start, len(lines)):
        for ch in lines[i]:
            if ch == '{':
                depth += 1; opened = True
            elif ch == '}':
                depth -= 1
                if opened and depth == 0:
                    return range(start, i + 1)
    return range(start, len(lines))


def declares(lines, name, within=None):
    pattern = re.compile(DECL.format(re.escape(name)))
    span = within if within is not None else range(len(lines))
    return [i for i in span if pattern.search(lines[i].split('//')[0])]


def check_ref(ref):
    if re.search(r'\.(swift|rs|c|py|tla):\d', ref):
        return 'line numbers drift; name a declaration instead (path::Type.member)'
    path, _, symbol = ref.partition('::')
    if '/' not in path:
        return 'name the file: path or path::Symbol'
    file = ROOT / path
    if not file.is_file():
        return 'file does not exist'
    if not symbol:
        return None
    lines = file.read_text(errors='replace').splitlines()
    owner, _, member = symbol.rpartition('.')
    if not owner:
        return None if declares(lines, member) else f'{member} is not declared in {path}'
    starts = declares(lines, owner)
    if not starts:
        return f'{owner} is not declared in {path}'
    if not any(declares(lines, member, bodies(lines, s)) for s in starts):
        return f'{owner} has no {member} in {path}'
    return None


def check_table(doc):
    problems, rows = [], 0
    in_table = False
    for n, line in enumerate(doc.read_text().splitlines(), 1):
        if not line.startswith('|'):
            in_table = False
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if set(line.replace('|', '').strip()) <= set('-: '):
            in_table = True
            continue
        if not in_table or len(cells) < 2:
            continue
        rows += 1
        code = cells[1]
        refs = REF.findall(code)
        if not refs and 'no production statement' not in code and not code.startswith('Historical'):
            problems.append(f'{doc.relative_to(ROOT)}:{n}: row "{cells[0]}" names no code in backticks')
        for ref in refs:
            why = check_ref(ref)
            if why:
                problems.append(f'{doc.relative_to(ROOT)}:{n}: `{ref}`: {why}')
    if rows == 0:
        problems.append(f'{doc.relative_to(ROOT)}: no correspondence table found')
    return problems, rows


def main():
    docs = sorted((ROOT / 'formal').glob('*/CORRESPONDENCE.md'))
    if not docs:
        sys.exit('no formal/*/CORRESPONDENCE.md found')
    problems, total = [], 0
    for doc in docs:
        p, rows = check_table(doc)
        problems += p; total += rows
    if problems:
        print('\n'.join(problems), file=sys.stderr)
        sys.exit(f'correspondence: {len(problems)} problem(s); fix the table or the model (formal/README.md)')
    print(f'correspondence: {total} rows in {len(docs)} tables name existing code')


main()
