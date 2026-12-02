#!/usr/bin/env python3
"""Regression fixtures for formal/check-correspondence.py and the TLA+ runners' jar path.

Each case builds a tiny tree in a temporary folder, so nothing in the checkout changes.
The comment cases come from the 2026-12-02 review: an old declaration left inside a block
comment hid a rename (missed failure), and a `}` inside a line comment ended a type body early
(false failure). Run: python3 -I formal/test_check_correspondence.py
"""
import importlib.util, os, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('check_correspondence', HERE / 'check-correspondence.py')
cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)

SWIFT = '''import Foundation
public final class FrameConnection: @unchecked Sendable {
    // } a brace in a comment must not close the class
    let label = "}"   // nor one in a string
    let open = "{\\(values["k"] ?? "}")"
    /* outer /* nested } */ still a comment { */
    func readFrame() throws -> Int { 1 }
    func duplicateOpenFD() throws -> Int32 { 0 }
}
'''
RUST = '''pub struct Queue { items: Vec<u8> }
impl Queue {
    // }
    fn label(&self) -> &'static str { "}" }
    fn brace(&self) -> char { '}' }
    fn raw(&self) -> &str { r#"} "quoted" }"# }
    fn push(&mut self, b: u8) { self.items.push(b) }
}
'''
# The same code without comment or string traps, so a missed failure cannot hide behind a false one.
SWIFT_PLAIN = '\n'.join(l for l in SWIFT.splitlines() if not l.lstrip().startswith(('//', '/*', 'let'))) + '\n'
RUST_PLAIN = '\n'.join(l for l in RUST.splitlines() if not l.lstrip().startswith(('//', 'fn label', 'fn brace', 'fn raw'))) + '\n'
TABLE = '''| Model | Code |
|---|---|
| Read | `{ref}` |
'''


class Correspondence(unittest.TestCase):
    def check(self, ref, swift=SWIFT, rust=RUST):
        with tempfile.TemporaryDirectory(prefix='dmx-cc-') as tmp:
            root = Path(tmp)
            (root / 'Sources').mkdir(); (root / 'guest').mkdir(); (root / 'formal/m').mkdir(parents=True)
            (root / 'Sources/Agent.swift').write_text(swift)
            (root / 'guest/exec.rs').write_text(rust)
            (root / 'formal/m/CORRESPONDENCE.md').write_text(TABLE.format(ref=ref))
            cc.ROOT = root
            problems, rows = cc.check_table(root / 'formal/m/CORRESPONDENCE.md')
            self.assertEqual(rows, 1)
            return problems

    def test_existing_names_pass(self):
        for ref in ['Sources/Agent.swift', 'Sources/Agent.swift::FrameConnection',
                    'Sources/Agent.swift::FrameConnection.readFrame',
                    'Sources/Agent.swift::FrameConnection.duplicateOpenFD',
                    'guest/exec.rs::Queue.push', 'guest/exec.rs::push']:
            self.assertEqual(self.check(ref), [], ref)

    def test_brace_in_comment_or_string_keeps_the_body_open(self):
        # Review case swift-valid-comment-brace: `// }` after the class line failed 19 rows.
        self.assertEqual(self.check('Sources/Agent.swift::FrameConnection.duplicateOpenFD'), [])
        self.assertEqual(self.check('guest/exec.rs::Queue.push'), [])

    def renamed(self, swift_edit, rust_edit):
        """Both edits must fail on the plain code and on the code with comment traps."""
        for swift, rust in [(SWIFT_PLAIN, RUST_PLAIN), (SWIFT, RUST)]:
            if swift_edit:
                self.assertEqual(self.check('Sources/Agent.swift::FrameConnection.duplicateOpenFD', swift=swift), [])
                self.assertTrue(self.check('Sources/Agent.swift::FrameConnection.duplicateOpenFD', swift=swift_edit(swift)))
            if rust_edit:
                self.assertEqual(self.check('guest/exec.rs::Queue.push', rust=rust), [])
                self.assertTrue(self.check('guest/exec.rs::Queue.push', rust=rust_edit(rust)))

    def test_rename_fails(self):
        self.renamed(lambda s: s.replace('duplicateOpenFD', 'renamedOpenFD'),
                     lambda r: r.replace('fn push(', 'fn renamed_push('))

    def test_rename_with_old_name_left_in_a_comment_fails(self):
        # Review cases swift-comment-declaration and rust-comment-declaration.
        self.renamed(lambda s: s.replace('duplicateOpenFD', 'renamedOpenFD').replace(
            '    func renamedOpenFD()', '    /* func duplicateOpenFD() throws -> Int32 {} */\n    func renamedOpenFD()'),
            lambda r: r.replace('fn push(', 'fn renamed_push(').replace(
            '    fn renamed_push(', '    /* fn push() {} */\n    fn renamed_push('))
        self.renamed(lambda s: s.replace('duplicateOpenFD', 'renamedOpenFD').replace(
            '    func renamedOpenFD()', '    /* see\n    func duplicateOpenFD() {}\n    */\n    func renamedOpenFD()'),
            lambda r: r.replace('fn push(', 'fn renamed_push(').replace(
            '    fn renamed_push(', '    /* /* nested */\n    fn push() {} */\n    fn renamed_push('))

    def test_old_name_left_in_a_string_fails(self):
        self.renamed(lambda s: s.replace('duplicateOpenFD', 'renamedOpenFD').replace(
            '    func renamedOpenFD()', '    let note = """\n    func duplicateOpenFD() {}\n    """\n    func renamedOpenFD()'),
            lambda r: r.replace('fn push(', 'fn renamed_push(').replace(
            '    fn renamed_push(', '    const NOTE: &str = r#"\n    fn push() {}\n    "#;\n    fn renamed_push('))

    def test_other_owner_missing_file_and_line_numbers_fail(self):
        self.assertTrue(self.check('Sources/Agent.swift::OtherType.readFrame'))
        self.assertTrue(self.check('Sources/Absent.swift::FrameConnection.readFrame'))
        self.assertTrue(self.check('Sources/Agent.swift:392-410'))

    def test_symbol_in_unsupported_language_fails(self):
        self.assertTrue(self.check('formal/m/CORRESPONDENCE.md::Read'))


class JarPath(unittest.TestCase):
    """A relative TLA2TOOLS must reach java as a path that exists from TLC's working folder."""

    def test_runners_resolve_a_relative_jar(self):
        with tempfile.TemporaryDirectory(prefix='dmx-jar-') as tmp:
            tmp = Path(tmp)
            (tmp / 'tools').mkdir(); (tmp / 'tools/tla2tools.jar').write_bytes(b'')
            bindir = tmp / 'bin'; bindir.mkdir()
            record = tmp / 'java-calls'
            # Records TLC's working folder and whether the -cp jar exists from there, then fails.
            (bindir / 'java').write_text(
                '#!/bin/sh\nwhile [ "$1" != "-cp" ]; do shift; done\n'
                f'if [ -f "$2" ]; then echo ok >> "{record}"; else echo "missing $2 from $PWD" >> "{record}"; fi\nexit 1\n')
            (bindir / 'java').chmod(0o755)
            env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', TLA2TOOLS='tools/tla2tools.jar')
            for runner in ['check.py', 'vm-device-lifetime/check.py', 'lifecycle-remaining/check-model.py']:
                record.unlink(missing_ok=True)
                subprocess.run([sys.executable, '-I', str(HERE / runner), '--out', str(tmp / 'out')],
                               cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
                self.assertTrue(record.exists(), f'{runner} never ran java')
                self.assertEqual(record.read_text().split('\n')[0], 'ok', f'{runner}: {record.read_text()}')


if __name__ == '__main__':
    unittest.main()
