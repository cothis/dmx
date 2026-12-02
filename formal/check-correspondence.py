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
Comments, string and character literals are blanked before names and braces are read, so an
old declaration left in a comment does not count and a `}` in a comment does not end a body.
Regression cases: formal/test_check_correspondence.py.
"""
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECL = r'\b(?:func|var|let|class|struct|enum|actor|protocol|extension|case|typealias|init|fn|impl|trait|mod|const|static|type)\s+(?:mut\s+)?{}\b'
REF = re.compile(r'`([^`]+)`')


CODE_SUFFIXES = {'.swift': 'swift', '.rs': 'rust', '.c': 'c', '.h': 'c'}
RUST_CHAR = re.compile(r"'(?:\\(?:u\{[0-9a-fA-F]+\}|x[0-9a-fA-F]{2}|.)|[^\\'\n])'")


def code_only(text, lang):
    """Text with comments and string/char literals replaced by spaces; newlines and columns kept."""
    out = list(text)
    n = len(text)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != '\n':
                out[k] = ' '

    def block_comment(i):  # text[i:i+2] == '/*'; Swift and Rust nest, C does not
        depth, j = 1, i + 2
        while j < n and depth:
            if text.startswith('/*', j) and lang != 'c':
                depth += 1; j += 2
            elif text.startswith('*/', j):
                depth -= 1; j += 2
            else:
                j += 1
        blank(i, j)
        return j

    def string(i):
        """Skip the literal starting at i; return its end. Swift interpolation is code."""
        j = i
        if lang == 'rust':
            if text[j] == 'b':
                j += 1
            if text[j] == 'r':  # raw: no escapes, ends at "###
                j += 1
                hashes = 0
                while text[j] == '#':
                    hashes += 1; j += 1
                end = text.find('"' + '#' * hashes, j + 1)
                end = n if end < 0 else end + 1 + hashes
                blank(i, end)
                return end
        hashes = 0
        while lang == 'swift' and text[j] == '#':
            hashes += 1; j += 1
        multi = lang == 'swift' and text.startswith('"""', j)
        close = ('"""' if multi else '"') + '#' * hashes
        escape = '\\' + '#' * hashes
        j += 3 if multi else 1
        start = i
        while j < n:
            if text.startswith(escape, j):
                k = j + len(escape)
                if lang == 'swift' and k < n and text[k] == '(':
                    blank(start, k + 1)
                    j = code(k + 1, inside_paren=True)  # returns just past the matching ')'
                    start = j - 1
                    continue
                j = k + 1
            elif text.startswith(close, j):
                j += len(close)
                break
            elif text[j] == '\n' and not multi and lang != 'rust':
                break  # unterminated single-line literal: stop at the line end
            else:
                j += 1
        blank(start, j)
        return j

    def code(i, inside_paren=False):
        depth = 0
        while i < n:
            ch = text[i]
            if text.startswith('//', i):
                end = text.find('\n', i)
                end = n if end < 0 else end
                blank(i, end); i = end
            elif text.startswith('/*', i):
                i = block_comment(i)
            elif ch == '"' or (lang == 'swift' and ch == '#' and re.match(r'#+"', text[i:i + 8])) or (
                    lang == 'rust' and re.match(r'(?:b?r#*|b)"', text[i:i + 8])
                    and not (i and (text[i - 1].isalnum() or text[i - 1] == '_'))):
                i = string(i)
            elif ch == "'" and lang in ('rust', 'c'):
                m = RUST_CHAR.match(text, i) if lang == 'rust' else re.compile(r"'(?:\\.|[^\\'\n])*'").match(text, i)
                if m:
                    blank(i, m.end()); i = m.end()
                else:
                    i += 1  # a Rust lifetime such as 'static
            elif inside_paren and ch == '(':
                depth += 1; i += 1
            elif inside_paren and ch == ')':
                if depth == 0:
                    return i + 1
                depth -= 1; i += 1
            else:
                i += 1
        return i

    code(0)
    return ''.join(out)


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
    return [i for i in span if pattern.search(lines[i])]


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
    lang = CODE_SUFFIXES.get(file.suffix)
    if not lang:
        return f'symbols are read from Swift, Rust or C files only; name {path} without ::'
    lines = code_only(file.read_text(errors='replace'), lang).splitlines()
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


if __name__ == '__main__':
    main()
