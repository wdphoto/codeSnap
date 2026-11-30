"""Exercise the printed interface and the executable users run from another folder."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

if __package__:
    from .worktree_case import WorktreeCase
else:
    from worktree_case import WorktreeCase
from codesnap.repo import Worktree
from codesnap.ui import main
from codesnap.views import card


LAUNCHER = Path(__file__).resolve().parents[1] / 'bin' / 'codesnap'


class CliTests(WorktreeCase):
    def test_printed_report_has_no_duplicate_summary_or_live_controls(self):
        self.git('init', '-q')
        self.put('src/beans.py', 'one\n')
        self.commit()
        self.put('lib/package.json', '{}\n')
        snap = Worktree(self.root).snapshot()
        output = StringIO()
        with patch('codesnap.ui.process_rows', return_value=['pane process']) as query, redirect_stdout(output):
            self.assertEqual(main(['--once', '--source', str(self.root)]), 0)
            query.assert_not_called()
            self.assertEqual(output.getvalue().splitlines(), card(snap))
            output.seek(0)
            output.truncate()
            self.assertEqual(main(['--once', '--details', '--session-wide', '--source', str(self.root)]), 0)
        self.assertTrue(query.call_args.args[1])
        rows = output.getvalue().splitlines()
        for line in card(snap):
            self.assertEqual(rows.count(line), 1)
        self.assertIn('pane process', rows)
        self.assertIn('lib/package.json', rows)
        self.assertNotIn('↵', output.getvalue())
        self.assertNotIn('0 modified', output.getvalue())
        self.assertNotIn('0 commits', output.getvalue())

    def test_launcher_uses_current_folder_when_piped_outside_rex(self):
        self.put('src/app.py', 'one\ntwo\n')
        self.put('README.md', 'notes\n')
        env = {k: v for k, v in os.environ.items() if not k.startswith('REX_')}
        result = subprocess.run(
            [str(LAUNCHER), '--details'], cwd=self.root, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=10,
        )
        rows = result.stdout.splitlines()
        self.assertEqual(rows[:3], [self.root.name, '3 LOC · 2 src · 2 files', 'Folder · Git history unavailable'])
        self.assertIn('Unavailable: No Rex terminal context', rows)
        self.assertFalse(self.state.exists())
