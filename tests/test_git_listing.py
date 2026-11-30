"""Exercise change-list limits with tiny pipes and real, disposable Git worktrees."""
import subprocess
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .worktree_case import WorktreeCase
else:
    from worktree_case import WorktreeCase
from codesnap.repo import Worktree, unpack_diff
from codesnap.scope import GitListing, Problem
from codesnap.views import card


class ChangeListingTests(WorktreeCase):
    def setUp(self):
        super().setUp()
        self.git('init', '-q')

    def assert_refused(self, tree, reason):
        mark = tree.mark_path.read_bytes()
        snap = tree.snapshot()
        self.assertNotIn('added', snap)
        self.assertNotIn('removed', snap)
        self.assertGreater(snap['project'].total.lines, 0)
        self.assertEqual(card(snap)[2:], ['Changes unavailable:', snap['delta_error']])
        self.assertIn(reason, snap['delta_error'])
        with self.assertRaisesRegex(Problem, reason):
            tree.review()
        self.assertEqual(tree.mark_path.read_bytes(), mark)
        return snap

    def test_shared_metadata_budget_and_exact_fit(self):
        self.put('tracked.py', 'old\n'); self.commit()
        tree = Worktree(self.root)
        self.put('tracked.py', 'new\n'); self.put('extra.py', 'one\n')
        diff_bytes = len(self.git('diff', '--raw', '--numstat', '-z', '--no-renames', 'HEAD'))
        name_bytes = len(self.git('ls-files', '-z', '--others', '--exclude-standard'))
        total = diff_bytes + name_bytes
        # First overflow during diff, then overflow only when combining the two commands.
        for cap in (diff_bytes - 1, total - 1):
            with self.subTest(cap=cap), patch('codesnap.scope.GIT_METADATA_BYTES', cap):
                snap = self.assert_refused(tree, 'metadata bytes')
                self.assertEqual(snap['project'].total.lines, 2)
                self.assertFalse(snap['project'].issues)
        with patch('codesnap.scope.GIT_METADATA_BYTES', total):
            snap = tree.snapshot()
            self.assertEqual((snap['modified'], snap['new'], snap['added'], snap['removed']), (1, 1, 2, 1))

    def test_path_cap_is_shared_and_an_index_deletion_counts_once(self):
        self.put('overlap', 'old\n'); self.put('tracked', 'old\n'); self.commit()
        tree = Worktree(self.root)
        self.git('rm', '--cached', 'overlap')
        for name in ('overlap', 'tracked', 'extra'):
            self.put(name, 'new\n')
        for cap in (1, 2):
            with self.subTest(cap=cap), patch('codesnap.scope.MAX_PATHS', cap):
                self.assert_refused(tree, 'paths')
        with patch('codesnap.scope.MAX_PATHS', 3):
            snap = tree.snapshot()
            self.assertEqual((snap['modified'], snap['new'], snap['deleted']), (2, 1, 0))
            self.assertEqual((snap['added'], snap['removed']), (3, 2))

    def test_dirty_mark_only_path_cannot_overfill_final_rows(self):
        for name in ('marked', 'current'):
            self.put(name, 'base\n')
        self.commit()
        tree = Worktree(self.root)
        self.put('marked', 'reviewed\n'); tree.review()
        self.put('marked', 'base\n'); self.put('current', 'other\n')
        with patch('codesnap.scope.MAX_PATHS', 1):
            # Git sees just 'current'; comparing to the dirty mark also changes 'marked'.
            snap = tree.snapshot()
            self.assertNotIn('added', snap)
            self.assertIn('Git listing limit reached', snap['delta_error'])

    def test_split_fields_preserve_special_names_and_binary_stats(self):
        tracked = ':tracked\tline\nfile'
        untracked = 'new\nfile\tname'
        self.put(tracked, 'before\n'); self.put('binary', b'\0x'); self.commit()
        tree = Worktree(self.root)
        self.put(tracked, 'first\nlast'); self.put('binary', b'\0y'); self.put(untracked, 'new')
        with patch('codesnap.scope.GIT_READ_CHUNK', 1):
            rows, skipped = tree.changes(tree.head())
        self.assertEqual(skipped, 0)
        self.assertEqual(rows, {tracked: ('M', 2, 1), 'binary': ('M', 0, 0), untracked: ('A', 1, 0)})


class StreamTests(unittest.TestCase):
    def failed_producer(self, script, reason, consume=None):
        # Real pipes exercise select, EOF and wait. Only the test producer is substituted for Git.
        children = []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            children.append(popen(*args, **kwargs))
            return children[-1]

        argv = [sys.executable, '-I', '-B', '-c', script]
        with patch('codesnap.scope.git_argv', return_value=argv), patch('codesnap.scope.subprocess.Popen', side_effect=start):
            listing = GitListing('.')
            with self.assertRaisesRegex(Problem, reason), listing.records('diff') as records:
                if consume:
                    consume(records, listing)
                else:
                    for raw in records:
                        listing.path(raw)
        child, = children
        self.assertIsNotNone(child.returncode)  # already reaped, not just sent a signal
        self.assertTrue(child.stdout.closed)
        return child.returncode

    def test_limit_or_timeout_reaps_a_still_running_producer(self):
        prefix = 'import os,time; '
        with patch('codesnap.scope.GIT_METADATA_BYTES', 8), patch('codesnap.scope.GIT_READ_CHUNK', 3):
            self.assertLess(self.failed_producer(prefix + "os.write(1,b'123456789'); time.sleep(3)", 'metadata bytes'), 0)
        with patch('codesnap.scope.MAX_PATHS', 1):
            self.assertLess(self.failed_producer(prefix + "os.write(1,b'a\\0b\\0'); time.sleep(3)", 'paths'), 0)
        with patch('codesnap.scope.GIT_LISTING_SECONDS', .2):
            self.assertLess(self.failed_producer(prefix + 'time.sleep(3)', 'timed out'), 0)

    def test_second_command_does_not_restart_the_deadline(self):
        with patch('codesnap.scope.time') as clock, patch('codesnap.scope.git_argv', return_value=[sys.executable, '-c', 'pass']):
            clock.monotonic.return_value = 10
            listing = GitListing('.')
            clock.monotonic.return_value = 14
            with listing.records('diff') as records:
                self.assertEqual(list(records), [])
            clock.monotonic.return_value = 16
            with patch('codesnap.scope.subprocess.Popen') as start, self.assertRaisesRegex(Problem, 'timed out'):
                with listing.records('ls-files') as records:
                    list(records)
            start.assert_not_called()

    def test_nonzero_exit_and_incomplete_records_are_not_success(self):
        self.assertEqual(self.failed_producer("import os; os.write(1,b'a\\0'); raise SystemExit(3)", 'exit 3'), 3)
        self.assertEqual(self.failed_producer("import os; os.write(1,b'unterminated')", 'missing final NUL'), 0)
        # The final NUL alone doesn't prove a diff is complete: a raw header needs its path.
        self.assertEqual(self.failed_producer("import os; os.write(1,b':100644 100644 a b M\\0')",
                                              'Malformed Git diff', unpack_diff), 0)


if __name__ == '__main__':
    unittest.main()
