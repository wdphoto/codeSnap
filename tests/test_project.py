"""Project size measures files on disk; review marks only affect the change rows."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from .worktree_case import WorktreeCase
else:  # discovery with -s tests, or direct execution
    from worktree_case import WorktreeCase
from codesnap.project import Size, measure
from codesnap.repo import Worktree
from codesnap.scope import regular
from codesnap.ui import card, details


class ProjectTests(WorktreeCase):
    def assert_reconciles(self, view):
        for groups in (view.languages, view.folders, view.packages):
            if groups:
                self.assertEqual(view.total, Size(*(sum(getattr(g, field) for g in groups.values())
                                                     for field in ('lines', 'source', 'files'))))

    def test_clean_baseline_then_staged_unstaged_untracked_mark_commit(self):
        self.git('init', '-q')
        self.put('.gitignore', 'local/\n'); self.put('local/x.py', 'skip\n')
        self.put('README.md', 'intro\n\nnotes\n'); self.put('src/api.py', 'one\n\n# comment\nlast')
        self.put('bin/check', '#!/usr/bin/env python3\nprint(1)\n')
        self.put('package.json', '{}'); self.put('src/web/package.json', '{}')
        self.put('src/web/ui.ts', 'a\r\nb\r\n'); self.put('blob.bin', b'hi\0x')
        self.put('vendor/v.py', 'skip\n'); self.put('yarn.lock', 'skip\n')
        self.git('add', '.'); self.git('commit', '-qm', 'baseline')
        w = Worktree(self.root/'src'); s = w.snapshot(); v = s['project']
        self.assertEqual((s['added'], s['removed']), (0, 0)); self.assertFalse(v.issues)
        self.assertEqual(v.total, Size(14, 8, 7)); self.assertEqual(v.languages['Python'], Size(6, 6, 2))
        self.assertEqual(v.folders['src/'], Size(7, 6, 3)); self.assertEqual(v.excluded['binary'], 1)
        self.assertEqual(v.packages, {'.': Size(11, 6, 5), 'src/web': Size(3, 2, 2)})
        self.assert_reconciles(v); self.assertEqual(len(card(s)), 4); self.assertIn('14 LOC', card(s)[1])
        rows, sections = details(s, ['A process'], False)
        self.assertTrue(rows[sections['l']].startswith('PROJECT')); self.assertTrue(rows[sections['d']].startswith('DEPENDENCIES'))
        self.assertTrue(rows[sections['p']].startswith('PROCESSES')); self.assertIn('BY FOLDER · top level', rows)
        self.put('src/api.py', 'staged\n'); self.git('add', 'src/api.py'); self.put('src/api.py', 'now\ntwo\n')
        (self.root/'README.md').unlink(); self.put('src/new.lua', 'a\nb\nc\n')
        self.git('rm', '--cached', 'bin/check')  # counted once despite index deletion
        v = w.snapshot()['project']; self.assertEqual(v.total, Size(12, 9, 7)); self.assert_reconciles(v)
        w.review(); self.assertEqual(w.snapshot()['added'], 0); self.assertEqual(w.snapshot()['project'].total, v.total)
        self.git('add', '-A'); self.git('commit', '-qm', 'checkpointed edits')
        reopened = Worktree(self.root).snapshot(); self.assertEqual(reopened['commits'], 1)
        self.assertEqual(reopened['project'].total, v.total)

    def test_plain_folder_without_git_or_history(self):
        self.put('pkg/package.json', '{"dependencies":{"local":"1"}}')
        self.put('pkg/tool.go', 'one\ntwo'); self.put('loose.xyz', 'a\rb\r'); self.put('empty', b'')
        for path in ['node_modules/a/x.js', 'build/x.c', '.tank/private.md', '.hidden/x.py',
                     'inner/.git/HEAD', 'inner/code.py']:
            self.put(path, 'not counted\n')
        (self.root/'loop').symlink_to(self.root, target_is_directory=True)
        (self.root/'link.py').symlink_to(self.root/'pkg/tool.go'); os.mkfifo(self.root/'fifo')
        with patch.dict(os.environ, {'PATH': '/no/git/here'}):
            s = Worktree(self.root).snapshot()
        self.assertFalse(s['git']); self.assertNotIn('commits', s); self.assertFalse(self.state.exists())
        v = s['project']; self.assertFalse(v.issues); self.assertEqual(v.total, Size(5, 2, 4))
        self.assertEqual(v.packages['(outside packages)'], Size(2, 0, 2)); self.assert_reconciles(v)
        self.assertEqual(v.excluded['link, special file or submodule'], 3)
        self.assertEqual(s['packages']['pkg/package.json'], {'runtime:local': '1'})
        self.assertIn('5 LOC', card(s)[1]); self.assertIn('unavailable', card(s)[2])

    def test_cache_budget_partial_and_recovery(self):
        self.put('a.py', 'one\n'); self.put('b.py', 'two\n'); w = Worktree(self.root)
        with patch('codesnap.project.READ_BUDGET', 4), patch('codesnap.project.regular', wraps=regular) as read:
            first = w.snapshot(); self.assertIn('partial', card(first)[1]); self.assertEqual(read.call_count, 1)
            self.assertIn('budget', ' '.join(first['project'].issues))
            v = w.snapshot()['project']; self.assertEqual((v.total.lines, read.call_count), (2, 2)); self.assertFalse(v.issues)
            w.snapshot(); self.assertEqual(read.call_count, 2)
            (self.root/'a.py').unlink(); self.put('b.py', 'b\nc\n')  # same bytes, different contents
            self.assertEqual(w.snapshot()['project'].total, Size(2, 2, 1)); self.assertEqual(read.call_count, 3)
        with patch('codesnap.project.MAX_FILE', 3):
            v = w.snapshot()['project']; self.assertEqual(v.total.files, 0); self.assertIn('per-file', ' '.join(v.issues))

    def test_git_inventory_limit_and_unusable_checkpoint(self):
        self.git('init', '-q')
        for name in ['a.py', 'b.py', 'c.py']:
            self.put(name, 'x'); self.git('add', name)
        w = Worktree(self.root)
        with patch('codesnap.scope.MAX_PATHS', 2):
            s = w.snapshot(); self.assertIn('partial', card(s)[1]); self.assertEqual(s['project'].total.files, 2)
        w.mark_path.write_text('bad data')
        s = Worktree(self.root).snapshot(); self.assertEqual(s['project'].total.lines, 3)
        self.assertEqual(card(s)[2:], ['Changes unavailable:', s['delta_error']])
        self.assertEqual(w.mark_path.read_text(), 'bad data')

    def test_line_endings_and_binary(self):
        for data, n in [(b'', 0), (b'\n', 1), (b'first\r\nlast', 2), (b'a\rb\r', 2), (b'a\n\n', 2)]:
            self.assertEqual(measure(Path('example.ts'), data), ('TypeScript', n, True))
        self.assertIsNone(measure(Path('misnamed.py'), b'x' * 9000 + b'\0'))


if __name__ == '__main__':
    unittest.main()
