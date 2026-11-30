"""Measure text widths offline, or check codeSnap's own fits in a visible, disposable Mac Rex workspace.

    python3 -B tests/probes/rex_width.py
    /usr/bin/python3 -B tests/probes/rex_width.py --native > /tmp/codesnap-width.jsonl

Native is opt-in: use a test desktop with one running local Rex client, its Remote Control already
on, existing Accessibility access and `xcrun swiftc`. It opens a new native window (can foreground
Rex); don't switch its session or open/close windows during the sweep. Never accepts a close dialog,
resizes a pre-existing window, sends a global keystroke, or changes config. Each JSON row records
observed geometry and text. This probe resizes only the new native window, NEVER codeSnap's float.
Rex preview.37 can retain the workspace after its server session is gone. The probe reports that
as a teardown failure rather than closing a window that may now show another session.
"""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlparse
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'lib'))
from codesnap.project import Overview, Size
from codesnap.rex import leaf_rect
from codesnap.ui import footer
from codesnap.views import breakdown_tables, card, cells, overview_columns

# This native fixture's small numeric columns fit at compact width. These independent
# expectations include the last column curses avoids; window widths below are macOS points.
TARGET = {'snapshot': (44, 4), 'overview': (44,)}
POINTS = (1488, 1260, 1240, 1220, 1120, 1100, 1080, 985, 965, 945, 850, 740, 720, 1488)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait(read, description, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = read()
        if result:
            return result
        time.sleep(.1)
    raise RuntimeError('Timed out: ' + description)


def measure_text():
    print('fixture            full body   title   title + hint   full folder table   overview target   (PTY columns)')
    for label, repo, branch, totals, delta in [
        ('demo', 'orchard', 'main', (26, 15, 4), (9, 2, 1, 1, 0, 0)),
        ('long name', 'harvest-dashboard', 'feature/harvest-summary', (12480, 9640, 82), (124, 38, 3, 4, 1, 1)),
        ('large counts', 'orchard', 'main', (1240000, 982000, 12048), (12345, 6789, 12, 34, 5, 1)),
    ]:
        size = Size(*totals)
        view = Overview(total=size, folders={'(root files)': size, 'src/': Size()})
        snap = dict(zip(('added', 'removed', 'new', 'modified', 'deleted', 'commits'), delta))
        title, *body = card(dict(snap, repo=repo, branch=branch, project=view, git=True, initial=True, base='1234567'))
        tables = breakdown_tables(view)
        table = tables['Folder'].render(None)
        print(f'{label:16} {max(map(cells, body))+1:10} {cells(title)+1:7} '
              f'{cells(title + "  ↵ details")+1:14} {max(map(cells, table))+1:19} {overview_columns(tables):17}')
    print('\nScrollable Git overview footer (minimum PTY columns):')
    for hint in ('Esc back', '↑↓ scroll', 'm mark', 'r refresh', 's scope', 'q close'):
        print(f'  {hint:10} {next(w for w in range(9, 100) if hint in footer(True, True, w-1))}')


class Rex:
    def __init__(self):
        self.exe = shutil.which('rex')
        check(self.exe, 'Rex CLI not found')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('REX_', 'GIT_'))}
        self.flags = ['--autostart=false', '--timeout', '4s']
        status = self('api', 'call', 'server.status')
        sockets = [l['endpoint'] for l in status['listeners'] if l['primary'] and l['transport'] == 'unix']
        check(len(sockets) == 1 and Path(unquote(urlparse(sockets[0]).path)).is_socket(), 'Requires a local Rex socket')
        self.flags += ['--server', sockets[0]]
        check(self('api', 'call', 'server.status')['instance_id'] == status['instance_id'], 'Local Rex server mismatch')
        apps = [c for c in self('client', 'ls', '--json')['clients']
                if (c.get('info') or {}).get('name') == 'Rex' and c['info'].get('platform') == 'macos']
        check(len(apps) == 1, 'Requires exactly one Mac Rex client on the local server')
        principal = apps[0].get('principal') or {}
        check(principal.get('transport') == 'unix' and principal.get('uid') == os.getuid() and principal.get('pid'),
              'Requires a same-user Mac client connected over the local socket')
        self.client, self.client_pid = apps[0]['client_id'], principal['pid']

    def __call__(self, *args, raw=False):
        out = subprocess.check_output([self.exe, *self.flags, *map(str, args)], env=self.env, text=True, timeout=8)
        return out if raw else json.loads(out or 'null')


@contextmanager
def workspace(rex, repo, marker, binary):
    # The AX helper remembers the existing window objects BEFORE requesting a new workspace.
    ax = subprocess.Popen([binary, marker], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          start_new_session=True)
    ready = opened = False
    sid = None

    def receive():
        check(select.select([ax.stdout], [], [], 15)[0], 'AX helper timed out')
        line = ax.stdout.readline()
        check(line, 'AX helper exited unexpectedly')
        data = json.loads(line)
        check('error' not in data, data.get('error'))
        return data

    def gui(command):
        ax.stdin.write(command + '\n')
        ax.stdin.flush()
        return receive()

    try:
        hello = receive()
        ready = hello.get('ready')
        check(ready and hello.get('pid') == rex.client_pid, 'Connected Rex client does not match the AX application')
        created = rex('new', marker, '--window', marker, '-c', repo, '--shell=none', '--json', '--', '/bin/sleep', '600')
        sid = created['session_id']
        origin = created['initial_windows'][0]['block_ids'][0]
        opened = True  # even a timed-out request may create a window; never retry the action
        rex('-C', rex.client, 'do', '-s', sid, '-b', origin, 'client.window.new', '--json')
        wait(lambda: gui('claim')['claimed'], 'exactly one new native window')
        gui('select')  # scoped sidebar row, not Go to Session in the last-used window
        wait(lambda: gui('size')['selected'], 'fixture selected in the new native window')
        yield created, gui
    finally:
        try:
            try:
                if opened and ax.poll() is None:
                    gui('close')  # requires our marker to still be selected in the retained new window
            finally:
                if sid:
                    try:
                        rex('kill', sid, raw=True)
                    except subprocess.CalledProcessError:  # the native close can also end our session
                        if any(s['session_id'] == sid for s in rex('ls', '--json')['sessions']):
                            raise
            if ready:
                result = gui('finish')  # check for disappearance AFTER releasing the server fixture
                check(result['originalsIntact'], 'A pre-existing native window frame changed during the run')
                check(not opened or result['closed'], 'Native close unconfirmed. Check only the disposable workspace for '
                      + marker + '; no confirmation dialog was accepted. Do not rerun over an unresolved window.')
        finally:
            ax.stdin.close()
            try:
                ax.wait(timeout=6)
            except subprocess.TimeoutExpired:
                ax.kill()  # only this probe's AX helper, not Rex
                ax.wait()
            ax.stdout.close()


def fixture(tmp, rex):
    repo = tmp / 'orchard'
    (repo / 'src/lib').mkdir(parents=True)
    harvest = repo / 'src/harvest.ts'
    old = [f'const v{i} = {i};\n' for i in range(8)]
    harvest.write_text(''.join(old))
    (repo / 'orchard.json').write_text('[\n' + '\n'*6 + ']\n')
    (repo / 'README.md').write_text('orchard\n'*3)
    for args in [('init', '-qb', 'main'), ('add', '.'), ('commit', '-qm', 'base')]:
        subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost', *args],
                       cwd=repo, env=dict(rex.env, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull), check=True)
    harvest.write_text(''.join(old[:6] + [f'export const x{i} = {i};\n' for i in range(4)]))
    (repo / 'src/lib/summary.ts').write_text('export {};\n'*5)
    helper = tmp / 'helper.py'
    helper.write_text('import os, runpy\n'
                      f'os.environ.update(XDG_STATE_HOME={str(tmp/"state")!r}, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)\n'
                      f'runpy.run_path({str(ROOT/"bin/codesnap")!r}, run_name="__main__")\n')
    return repo, helper


class Probe:
    def __init__(self, rex, created, gui):
        self.rex, self.gui = rex, gui
        self.sid = created['session_id']
        self.wid = created['initial_windows'][0]['window_id']
        self.origin = created['initial_windows'][0]['block_ids'][0]

    def window(self):
        return next(w for w in self.rex('api', 'call', '-s', self.sid, 'session.view')['windows'] if w['window_id'] == self.wid)

    def grid(self, block):
        g = self.rex('block', 'call', '-s', self.sid, '-b', block, 'size')
        check(g['owner'] == self.rex.client, 'PTY not owned by the test Mac client')
        return [g['columns'], g['rows']]

    def geometry(self):
        w = self.window()
        layer = next(l for l in w['layers'] if l['layer_id'] == self.lid)
        check(layer['kind'] == 'floating' and [(b['block_id'], b['label']) for b in layer['blocks']] == [(self.bid, 'codeSnap')],
              'No longer the single-block probe popup')
        rect = next(r for r in (leaf_rect(l.get('layout'), self.origin) for l in w['layers']) if r)
        return w, rect, layer['bounds']

    def press(self, key):
        check(self.window()['focused_block_id'] == self.bid, 'Probe lost keyboard focus')
        self.rex('send-key', '-s', self.sid, key, raw=True)  # session-directed to test real focus

    def capture(self):
        return self.rex('capture', '-s', self.sid, '-b', self.bid, '--trim', raw=True).rstrip().splitlines()

    def settled(self, mode):
        previous = None

        def read():
            nonlocal previous
            size = self.gui('size')
            check(size['selected'], 'Disposable session no longer selected')
            w, rect, bounds = self.geometry()
            check(w['focused_block_id'] == self.bid, 'Sizing changed keyboard focus')
            screen = self.capture()
            data = dict(points=[size['width'], size['height']], origin=self.grid(self.origin), popup=self.grid(self.bid),
                        rect=rect, bounds=bounds, summary=screen[:4],
                        folder=next((line for line in screen if line.startswith('Folder tree')), None))
            stable = previous == data
            previous = data
            # Don't accept a regressing proportional width just because it exceeds a floor.
            fits = all(target <= visible <= target+1 or
                       (visible < target and math.isclose(bounds[i+2], rect[i+2], abs_tol=1e-6))
                       for i, (visible, target) in enumerate(zip(data['popup'], TARGET[mode])))
            return data if stable and fits and any('LOC' in line for line in screen[:3]) else None

        time.sleep(.15)  # AX returning is not a PTY or curses repaint acknowledgement
        try:
            return wait(read, f'two matching {mode} samples at target width or pane cap')
        except RuntimeError as exc:
            raise RuntimeError(f'{exc}; last observation: {previous}') from exc

    def sweep(self, layout, repo, helper):
        height = self.gui('size')['height']
        opened = self.rex('do', '-s', self.sid, '-b', self.origin, ROOT/'rex/codesnap.lua', '--action', 'codesnap',
                          'path='+str(repo), 'helper='+str(helper), 'refresh=0', '--json')
        self.bid, self.lid = opened['block_ids'][0], opened['layer_id']
        wait(lambda: '26 LOC' in '\n'.join(self.capture()), 'fixture snapshot')
        for mode in ('snapshot', 'overview'):
            if mode == 'overview':
                self.press('enter')
                wait(lambda: 'Folder tree' in '\n'.join(self.capture()), 'expanded view')
            first = None
            for width in POINTS:
                self.gui(f'width {width}')
                data = self.settled(mode)
                x, y, w, h = data['bounds']
                ox, oy, ow, oh = data['rect']
                check(w <= ow+1e-6 and math.isclose(x+w/2, ox+ow/2, abs_tol=1e-6), 'Not centered inside origin')
                first = first or data
                check(data['points'][1] == height and data['popup'][1] == first['popup'][1]
                      and data['bounds'][1::2] == first['bounds'][1::2], 'Height changed during width-only sweep')
                if data['popup'][0] >= 26:
                    check(data['summary'][1] == '26 LOC · 15 src · 4 files', 'Missing full project counts')
                elif data['popup'][0] >= 17:
                    check('4 files' in data['summary'][1] and 'vs ' in data['summary'][2]
                          and '…' not in data['summary'][2], 'Compact renderer lost a count or baseline')
                print(json.dumps(dict(layout=layout, mode=mode, requested=width, **data), ensure_ascii=False), flush=True)
            check(data['summary'] == first['summary'] and data['points'] == first['points']
                  and all(abs(a-b) <= 1 for a, b in zip(data['popup'], first['popup'])),
                  'Growing back did not restore the original grid and text')
            # Don't wait for intermediate paints: the last native width must win.
            for width in (985, 720, 1220, 850):
                self.gui(f'width {width}')
            burst = self.settled(mode)
            check(burst['points'] == [850, height], 'Drag burst did not settle at its last size')
            print(json.dumps(dict(layout=layout, mode=mode, burst=True, **burst), ensure_ascii=False), flush=True)
        self.press('enter')
        wait(lambda: len(self.capture()) == 4, 'collapse to the snapshot')
        self.press('q')
        wait(lambda: self.window()['focused_block_id'] == self.origin, 'focus returned to origin')


def native():
    check(sys.platform == 'darwin', '--native requires macOS')
    rex = Rex()
    with tempfile.TemporaryDirectory(prefix='cs-width-', dir='/tmp') as d:
        tmp = Path(d)
        binary = tmp / 'window'
        subprocess.run(['xcrun', 'swiftc', Path(__file__).with_name('RexWidthWindow.swift'), '-o', binary], check=True, timeout=60)
        repo, helper = fixture(tmp, rex)
        marker = 'cs-width-' + uuid.uuid4().hex[:10]
        with workspace(rex, repo, marker, binary) as (created, gui):
            probe = Probe(rex, created, gui)
            probe.sweep('single', repo, helper)
            rex('split', '-s', probe.sid, '-b', probe.origin, '--split=left', '--ratio', '50', '--focus=false',
                '--shell=none', '--json', '--', '/bin/sleep', '600')
            probe.sweep('split', repo, helper)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true', help='open and resize a temporary, separately identified Mac Rex workspace')
    if parser.parse_args().native:
        native()
    else:
        measure_text()
