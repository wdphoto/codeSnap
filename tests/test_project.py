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
from codesnap.views import card, cells, overview, report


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
        rows = report(s, ['A process'], False)
        self.assertEqual(rows.count(card(s)[1]), 1)
        self.assertEqual(rows.count(card(s)[2]), 1)
        for label in ('Language', 'Folder', 'Package'):
            self.assertTrue(any(row.startswith(label) and 'LOC' in row for row in rows))
        self.assertIn('src/web/package.json', rows)
        self.assertIn('A process', rows)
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

    def test_folder_tree_precedes_languages_and_counts_subtrees(self):
        self.put('src/api/v1/internal/routes.py', 'x\n' * 4)
        self.put('src/api/info.md', 'notes\n'); self.put('src/tool.py', 'run\n')
        self.put('src/ui/view.js', 'x\n' * 2); self.put('docs/api/help.md', 'x\n' * 2)
        self.put('README.md', 'root\n'); self.put('src/only-binary/image', b'\0x')
        w = Worktree(self.root); snap = w.snapshot(); view = snap['project']
        self.assertEqual(view.total, Size(11, 7, 6)); self.assert_reconciles(view)
        self.assertEqual(view.subfolders['src/']['api/'], Size(5, 4, 2))
        self.assertEqual(view.subfolders['docs/']['api/'], Size(2, 0, 1))
        expected = [('├─ src/', 8, 4), ('│  ├─ api/', 5, 2), ('│  │  └─ v1/', 4, 1),
                    ('│  └─ ui/', 2, 1), ('├─ docs/', 2, 1), ('│  └─ api/', 2, 1), ('└─ (root files)', 1, 1)]
        for width in (None, 52):  # plain report and live overview
            rows, headings = overview(snap, [], False, width)
            folder, language = headings['Folder'], headings['Language']
            self.assertLess(folder, language)
            tree = rows[folder + 1:language - 1]
            self.assertEqual(len(tree), len(expected))  # no binaries, filenames or fourth level
            for row, (label, lines, files) in zip(tree, expected):
                self.assertTrue(row.startswith(label), row)
                self.assertEqual(row[len(label):].split()[:2], [str(lines), str(files)])
        (self.root / 'src/ui/view.js').unlink()
        self.assertNotIn('ui/', w.snapshot()['project'].subfolders['src/'])

    def test_single_top_folder_keeps_children_visible_in_a_narrow_pane(self):
        self.put('src/資料ツールと機能/lib/tool.py', 'one\n')
        rows, headings = overview(Worktree(self.root).snapshot(), [], False, width=21)
        tree = rows[headings['Folder']:headings['Language'] - 1]
        self.assertEqual(len(tree), 4)  # header, src/, its child, and lib/
        self.assertTrue(tree[2].startswith('   └─ 資料') and '…' in tree[2])
        self.assertTrue(tree[3].startswith('      └─ lib/'))
        self.assertTrue(all(cells(row) <= 21 for row in tree))

    def test_manifest_cache_has_its_own_read_budget(self):
        self.put('a/package.json', '{}'); self.put('b/package.json', '{}')
        tree = Worktree(self.root)
        with patch('codesnap.packages.MANIFEST_BUDGET', 2):
            first = tree.snapshot()
            self.assertEqual(set(first['packages']), {'a/package.json'})
            self.assertEqual(first['project'].total.files, 2)
            self.assertIn('Package read budget reached (1 skipped)', first['issues'])
            second = tree.snapshot()  # cached a leaves the budget for b
            self.assertEqual(set(second['packages']), {'a/package.json', 'b/package.json'})
            self.assertFalse(second['issues'])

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
