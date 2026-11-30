from concurrent.futures import Future
import curses
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

if __package__:
    from .worktree_case import WorktreeCase
else:  # discovery with -s tests, or direct execution
    from worktree_case import WorktreeCase
from codesnap.project import Overview, Size
from codesnap.repo import Worktree
from codesnap.scope import Problem
from codesnap.rex import Context, LABEL, TERMINAL
from codesnap.ui import interactive
from codesnap.views import card, cells, clean, report, size_table


class RepoTests(WorktreeCase):
    def test_real_git_counts_dirty_mark_commit_and_reopen(self):
        self.git('init','-q'); self.put('a', 'one\ntwo\n'); self.put('gone','bye\n')
        self.put('.gitignore','ignored\n'); self.commit()
        self.put('a','one\nreplacement\n'); (self.root/'gone').unlink()
        self.put('odd\tname\n','new\nlast'); self.put('stage','staged\n'); self.git('add','stage'); self.put('stage','staged\nnext\n')
        self.put('ignored','not counted\n'); self.put('image',b'J\0P\nG'); self.put('.tank/note.md','skip\n')
        w=Worktree(self.root); first=w.snapshot()
        self.assertEqual((first['added'], first['removed'],first['new'],first['modified'],first['deleted']), (5,2,3,1,1))
        self.assertEqual(len(card(first)),4); self.assertIn('vs ',card(first)[2]); self.assertEqual(first['commits'],0)
        w.review(); self.assertEqual(w.snapshot()['added'],0)
        self.commit(); self.put('odd\tname\n','new\nlast\nthird\n'); self.put('gone','back\n')
        s=Worktree(self.root).snapshot()
        self.assertEqual((s['added'],s['removed'],s['new'],s['modified'],s['commits']),(3,1,1,1,1))
        self.assertNotIn(b'replacement', w.mark_path.read_bytes()); self.assertIn('since ',card(s)[2])

    def test_staged_then_untracked_same_path_is_not_double_counted(self):
        self.git('init','-q'); self.put('a','original\n'); self.commit(); w=Worktree(self.root)
        self.git('rm','--cached','a'); s=w.snapshot()
        self.assertEqual((s['new'],s['deleted'],s['added'],s['removed']),(0,0,0,0))

    def test_unborn_initial_mark_and_first_commit(self):
        self.git('init','-q'); self.put('x','first\n'); w=Worktree(self.root)
        self.assertEqual(w.snapshot()['added'],1); self.commit()
        self.assertEqual((w.snapshot()['commits'],w.snapshot()['added']),(1,1))

    def test_packages_changed_and_details(self):
        self.git('init','-q'); self.put('apps/web/package.json','{"dependencies":{"a":"1"}}'); self.commit(); w=Worktree(self.root/'apps/web')
        self.put('apps/web/package.json',json.dumps({'dependencies':{'a':'2'},'devDependencies':{'b':'3'}}))
        self.put('apps/web/src/run.js','work\n'); self.put('lib/package.json','{"peerDependencies":{"c":"1"}}')
        s=w.snapshot(); self.assertEqual(s['touched'],['apps/web','lib'])
        self.assertIn(('apps/web/package.json','~','runtime:a'),s['deps_changed']); self.assertIn(('lib/package.json','+','peer:c'),s['deps_changed'])
        self.assertIn('  dev  b  3', report(s,['pane process'],False)); w.review(); s=w.snapshot()
        self.assertEqual(s['deps_changed'],[]); self.assertEqual(s['modified'],0)
        self.put('apps/web/package.json','{'); s=w.snapshot()
        self.assertIn('Cannot read apps/web/package.json', s['issues'])
        self.assertFalse(s['deps_changed'])
        self.assertNotIn('partial', card(s)[2])  # the Git line counts are complete

    def test_removed_manifest_owns_changes_but_not_current_loc(self):
        self.git('init', '-q')
        self.put('pkg/package.json', '{"dependencies":{"beans":"^1"}}'); self.commit()
        tree = Worktree(self.root)
        (self.root / 'pkg/package.json').unlink()
        self.put('pkg/app.py', 'run\n')
        snap = tree.snapshot()
        self.assertEqual(snap['project'].packages, {})
        self.assertEqual(snap['touched'], ['pkg'])
        self.assertEqual(snap['deps_changed'], [('pkg/package.json', '-', 'runtime:beans')])

    def test_plain_folder_dependencies_no_fake_git(self):
        self.put('package.json','{"optionalDependencies":{"db":"2"}}'); s=Worktree(self.root).snapshot()
        self.assertFalse(s['git']); self.assertNotIn('added',s); self.assertEqual(len(card(s)),4)
        self.assertIn('  optional  db  2',report(s,[],False));self.assertFalse(self.state.exists())

    def test_untracked_budget_applies_to_each_remaining_read(self):
        self.git('init', '-q')
        self.put('a', 'a\n'); self.put('b', 'b\nb\n'); self.put('c', 'c')
        tree = Worktree(self.root)
        with patch('codesnap.repo.UNTRACKED_BUDGET', 3):
            snap = tree.snapshot()
            # Only a and c fit. b is still a new file, not a four-byte read on a one-byte budget.
            self.assertEqual((snap['new'], snap['added']), (3, 2))
            self.assertTrue(any('Partial totals' in issue for issue in snap['issues']))
            self.assertIn('partial', card(snap)[2])
            with self.assertRaises(Problem):
                tree.review()

    def test_malformed_mark_does_not_hide_loc_or_replace_checkpoint(self):
        self.git('init', '-q'); self.put('a.py', 'original\n'); self.commit()
        path = Worktree(self.root).mark_path
        valid = json.loads(path.read_text())
        for mark in ({k: v for k, v in valid.items() if k != 'time'},
                     dict(valid, files={'a.py': {'sha': '0' * 64, 'lines': [{}]}})):
            with self.subTest(mark=mark):
                raw = json.dumps(mark)
                path.write_text(raw)
                snap = Worktree(self.root).snapshot()
                self.assertEqual(snap['project'].total.lines, 1)
                self.assertEqual(card(snap)[2:], ['Changes unavailable:', snap['delta_error']])
                self.assertEqual(path.read_text(), raw)

    def test_unrelated_history_does_not_report_zero_commits(self):
        self.git('init', '-q'); self.put('a', 'base\n'); self.commit()
        tree = Worktree(self.root)
        self.git('checkout', '-q', '--orphan', 'separate-history')
        self.put('a', 'unrelated\n'); self.commit()
        snap = tree.snapshot()
        self.assertIsNone(snap['commits'])
        self.assertIn('history diverged', card(snap)[3])

    def test_mark_refused_without_replacing_on_partial(self):
        self.git('init','-q'); self.put('ref','data\n'); self.commit(); w=Worktree(self.root); old=w.mark_path.read_bytes()
        (self.root/'link').symlink_to('/dev/null'); self.assertTrue(w.snapshot()['issues'])
        with self.assertRaises(Problem):w.review()
        self.assertEqual(old,w.mark_path.read_bytes())

    def test_worktree_separation_and_terminal_sanitizing(self):
        self.git('init','-q'); self.put('x','x\n'); self.commit(); second=self.root.parent/'other tree'; self.git('worktree','add','-qb','side',str(second))
        self.assertNotEqual(Worktree(self.root).mark_path, Worktree(second).mark_path)
        self.assertNotIn('\x1b', clean('a\x1b[0mb\n'))


class RexTests(unittest.TestCase):
    def setUp(self):
        def b(id, name, creator=TERMINAL):return {'block_id':id,'label':name,'creator_name':creator}
        self.calls=[]
        self.view={'session_id':'s', 'windows':[
            {'window_id':'w','label':'app','layers':[{'kind':'tiled','blocks':[b('b','agent'),b('fs','files','fs')]},{'kind':'floating','layer_id':'l','blocks':[b('own',LABEL)]}]},
            {'window_id':'other','label':'logs','layers':[{'kind':'tiled','blocks':[b('z','server')]}]}]}
        def call(*a):
            self.calls.append(a)
            if 'session.view' in a:return self.view
            if 'session.resize_layer' in a:return {}
            self.assertIn('s',a); self.assertIn('-b',a)
            if a[-1]=='process':return {'foreground':{'pid':20,'name':'pi'},'ancestors':[{'pid':10,'name':'sh'}],'child':{'pid':10,'name':'sh'}}
            if a[-1]=='ports':return {'status':'partial','ports':[{'pid':36,'port':3000}], 'processes':[{'pid':36,'name':'node'}]}
            self.fail(a)
        self.window = self.view['windows'][0]
        self.window['layers'][0]['layout'] = {'split': {
            'before': {'block_id': 'fs', 'rect': [0, 0, .5, 1]},
            'after': {'block_id': 'b', 'rect': [.5, 0, .5, 1]},
        }}
        self.ctx = Context('s', 'w', 'own', call, hosted=True, origin='b')

    def test_window_and_session_scope(self):
        x=self.ctx.processes(); self.assertIn('  20  pi  foreground',x); self.assertIn('  36  node  listener :3000',x)
        self.assertEqual([a[a.index('-b')+1] for a in self.calls if '-b' in a],['b','b']);self.assertTrue(any('partial' in r for r in x))
        self.calls.clear(); y=self.ctx.processes(True);self.assertTrue(any('logs / server' in r for r in y));self.assertFalse(any('fs' in a or 'own' in a for a in self.calls))

    def assert_resize(self, expanded, expected):
        self.ctx.resize(expanded)
        args = self.calls[-1]
        self.assertEqual(args[:-1], ('api', 'call', '-s', 's', 'session.resize_layer'))
        request = json.loads(args[-1])
        self.assertEqual(request['layer_id'], 'l')
        self.assertEqual(len(request['bounds']), 4)
        for actual, want in zip(request['bounds'], expected):
            self.assertAlmostEqual(actual, want)

    def test_resize_centers_on_origin_not_popup_focus(self):
        self.window['focused_block_id'] = 'own'
        self.assert_resize(True, [.5, .09, .5, .82])
        self.assert_resize(False, [.57, .375, .36, .25])
        self.window['tiled_zoomed_block_id'] = 'b'
        self.assert_resize(True, [.125, .09, .75, .82])
        self.assert_resize(False, [.32, .375, .36, .25])

    def test_resize_does_not_guess_when_origin_moves_to_another_window(self):
        self.ctx.origin = 'z'
        with self.assertRaisesRegex(Problem, 'originating block left'):
            self.ctx.resize(True)
        self.assertFalse(any('session.resize_layer' in args for args in self.calls))

    def test_resize_only_own_layer(self):
        self.view['windows'][0]['layers'][1]['blocks'][0]['block_id']='someone-else'
        with self.assertRaises(Problem):self.ctx.resize(False)
        self.view['windows'].pop(0)
        with self.assertRaises(Problem):self.ctx.processes(True)


class RefreshTests(unittest.TestCase):
    def drive(self, events, *interval, snapshot=None, size=(12, 80)):
        # Ready futures and a simulated curses clock: test a minute of idle time
        # without sleeping or depending on the speed of Git/the terminal.
        repo, ctx, screen = Mock(), Mock(), Mock()
        repo.root = Path('/demo')
        repo.snapshot.return_value = snapshot or dict(repo='demo', git=False, project=Overview(), packages={}, issues=[], deps_changed=[])
        ctx.processes.return_value = ['pane process']
        screen.getmaxyx.return_value = size
        frame = {}
        self.frames = []
        screen.erase.side_effect = frame.clear
        screen.addstr.side_effect = lambda y, x, value, attr: frame.__setitem__(y, value)
        events = iter(events)
        waits = []
        clock = 0

        def key():
            nonlocal clock
            ms = screen.timeout.call_args.args[0]
            if 0 < ms <= 141:  # awaiting completion of submitted work
                clock += ms / 1000
                return -1
            waits.append(ms)
            self.frames.append('\n'.join(frame[y] for y in sorted(frame)))
            event = next(events)
            if event is None:  # let a scheduled deadline elapse
                self.assertGreater(ms, 0)
                clock += ms / 1000
                return -1
            return ord(event) if isinstance(event, str) else event

        def finished(fn, *args):
            future = Future()
            future.set_result(fn(*args))
            return future

        screen.getch.side_effect = key
        with patch('codesnap.ui.ThreadPoolExecutor') as pool, patch('codesnap.ui.curses.curs_set'), \
                patch('codesnap.ui.time.monotonic', side_effect=lambda: clock):
            pool.return_value.submit.side_effect = finished
            interactive(screen, repo, ctx, *interval)
        return repo, ctx, waits

    def test_default_sleeps_a_minute_between_reads(self):
        repo, ctx, waits = self.drive([None, 'q'])
        self.assertEqual(repo.snapshot.call_count, 2)
        self.assertTrue(all(abs(ms - 60000) <= 1 for ms in waits), waits)
        ctx.processes.assert_not_called()

    def test_expansion_is_one_overview_and_escape_always_collapses(self):
        n = Size(25, 25, 3)
        view = Overview(n, {'Python': n}, {'src/': n}, {'lib': n})
        snap = dict(repo='demo', git=True, project=view, initial=True, base='a1234567',
                    added=2, removed=0, new=0, modified=1, deleted=0, commits=0,
                    packages={'lib/package.json': {}}, issues=[], deps_changed=[])
        _, ctx, _ = self.drive(['\n', '\t', 'p', '\x1b', 'q'], 0, snapshot=snap, size=(32, 80))
        compact, expanded, after_tab, after_jump, collapsed = self.frames
        self.assertEqual(compact, collapsed)
        self.assertEqual(len(compact.splitlines()), 4)
        self.assertEqual(expanded.count('25 LOC'), 1)
        self.assertEqual(expanded.count('+2 −0'), 1)
        for item in ('Language: Python', 'Folder: src/', 'Package: lib', 'lib/package.json', 'pane process'):
            self.assertIn(item, expanded)
        # The whole report fits. Neither Tab nor a scroll shortcut replaces any content.
        self.assertEqual(expanded, after_tab)
        self.assertEqual(expanded, after_jump)
        self.assertEqual(ctx.resize.call_args_list, [call(True), call(False)])
        ctx.processes.assert_called_once_with(False)

    def test_scrolling_crosses_headings_in_one_buffer(self):
        packages = {f'{i:02}/package.json': {} for i in range(10)}
        snap = dict(repo='demo', git=False, project=Overview(), packages=packages, issues=[], deps_changed=[])
        _, ctx, _ = self.drive(['e', 'd', curses.KEY_UP, curses.KEY_NPAGE, 'p', curses.KEY_PPAGE, 'l', 'q'],
                               0, snapshot=snap, size=(7, 32))
        _, top, deps, up, down, end, preceding, start = self.frames
        self.assertIn('Direct dependencies', deps)
        self.assertIn('00/package.json', deps)
        self.assertNotIn('pane process', deps)
        self.assertNotEqual(deps, up)
        self.assertIn('01/package.json', down)
        self.assertNotIn('00/package.json', down)
        self.assertIn('pane process', end)
        self.assertRegex(preceding, r'\d\d/package\.json')  # one page up from processes is still the dependency list
        self.assertNotIn('pane process', preceding)
        self.assertEqual(start, top)
        ctx.processes.assert_called_once_with(False)

    def test_narrow_table_keeps_names_and_loc_in_view(self):
        name = '資料' * 10
        groups = {name: Size(2345, 234, 2)}
        header, row = size_table('Folder', groups.items(), 2345, 18)
        self.assertEqual(header.split(), ['Folder', 'LOC'])
        self.assertTrue(row.startswith('資料') and row.endswith('2,345'))
        self.assertLessEqual(cells(row), 18)
        full_header, full_row = size_table('Folder', groups.items(), 2345, None)
        self.assertIn(name, full_row)
        self.assertIn('%LOC', full_header)

    def test_plain_mark_keeps_current_size_without_an_extra_scan(self):
        repo, _, _ = self.drive(['m', 'q'], 0)
        self.assertEqual(repo.snapshot.call_count, 1)
        repo.review.assert_not_called()

    def test_manual_mode_waits_for_keys_in_both_views(self):
        repo, ctx, waits = self.drive(['e', 'p', 's', 'r', '\x1b', 'r', 'q'], 0)
        self.assertEqual(waits, [-1] * 7)
        self.assertEqual(repo.snapshot.call_count, 3)  # launch and two r keys
        self.assertEqual(ctx.processes.call_args_list, [call(False), call(True), call(True)])
        repo.review.assert_not_called()


if __name__ == '__main__':
    unittest.main()
