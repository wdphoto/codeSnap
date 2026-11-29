"""Scope all calls to the originating Rex session. Never enumerate host processes."""
import json
import os
from pathlib import Path
import subprocess
import time

from .repo import Problem

SMALL = [.625, .73, .36, .25]
LARGE = [.235, .16, .75, .82]
LABEL = 'codeSnap'
TERMINAL = 'com.superlogical.terminal'


def request(*argv):
    try:
        bindir = os.environ.get('REX_BIN_DIR', '')
        bundled = Path(bindir)/'rex'
        exe = str(bundled) if bundled.is_absolute() and bundled.is_file() else 'rex'
        result = subprocess.run([exe, '--autostart=false', '--timeout', '1s', *argv],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=1.5)
        if result.returncode:
            raise Problem(os.fsdecode(result.stderr).strip()[:180] or 'Rex call failed')
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        raise Problem('Rex unavailable or timed out') from e


class Context:
    def __init__(self, session=None, window=None, block=None, call=request, hosted=False):
        self.session, self.window = session, window
        self.block = block or os.getenv('REX_BLOCK')
        self.call, self.hosted = call, hosted

    def resolve(self):
        if self.session and self.window:
            return
        if not self.block:
            raise Problem('No Rex terminal context')
        me = self.call('whoami', '--json')
        if me.get('block_id') != self.block or not me.get('window_id') or not me.get('session_id'):
            raise Problem('Originating Rex window is unavailable')
        self.session, self.window = me['session_id'], me['window_id']

    def view(self):
        self.resolve()
        view = self.call('api', 'call', '-s', self.session, 'session.view')
        if view.get('session_id') != self.session or not any(w['window_id'] == self.window for w in view.get('windows', [])):
            raise Problem('Originating window left this session')
        return view

    def resize(self, expanded):
        if not self.hosted:
            return  # standalone terminal: only change the rendering
        for window in self.view()['windows']:
            if window['window_id'] != self.window:
                continue
            for layer in window.get('layers', []):
                blocks = layer.get('blocks', [])
                if (layer.get('kind') == 'floating' and len(blocks) == 1
                        and blocks[0].get('block_id') == self.block and blocks[0].get('label') == LABEL):
                    self.call('api', 'call', '-s', self.session, 'session.resize_layer',
                              json.dumps({'layer_id': layer['layer_id'], 'bounds': LARGE if expanded else SMALL}))
                    return
        raise Problem('Not resizing: this is not the original single-block codeSnap layer')

    def processes(self, session_wide=False):
        windows = self.view()['windows']
        rows = []
        seen = set()
        deadline = time.monotonic() + 3
        for w in windows:
            if not session_wide and w['window_id'] != self.window:
                continue
            for layer in w.get('layers', []):
                for b in layer.get('blocks', []):
                    bid = b['block_id']
                    if b.get('creator_name') != TERMINAL or (self.hosted and bid == self.block) or bid in seen:
                        continue
                    if len(seen) >= 24 or time.monotonic() > deadline:
                        return rows + ['… partial: pane/time limit']
                    seen.add(bid)
                    label = '%s / %s' % (w.get('label') or w['window_id'][-8:], b.get('label') or bid[-8:])
                    try:
                        proc = self.call('block', 'call', '-s', self.session, '-b', bid, 'process')
                        if proc.get('last_exit') is not None and not proc.get('foreground') and not proc.get('child'):
                            rows.append(label + ' — exited')
                            continue
                        pids = {}
                        for role, p in [('foreground', proc.get('foreground')),
                                        *(( 'parent', a) for a in proc.get('ancestors', [])),
                                        ('child', proc.get('child'))]:
                            if p and p.get('pid') and p['pid'] not in pids:
                                pids[p['pid']] = [Path(p.get('script') or p.get('name') or '?').name, role]
                        partial = ''
                        try:
                            listeners = self.call('block', 'call', '-s', self.session, '-b', bid, 'ports')
                            if listeners.get('status') != 'ok' or listeners.get('truncated'):
                                partial = ' (listener list partial)'
                            names = {p['pid']: p.get('name') or '?' for p in listeners.get('processes', [])}
                            for port in listeners.get('ports', []):
                                pid = port.get('pid')
                                if not pid:
                                    continue
                                item = pids.setdefault(pid, [names.get(pid, '?'), 'listener'])
                                tag = ':' + str(port['port'])
                                if tag not in item[2:]:
                                    item.append(tag)
                        except Problem:
                            partial = ' (listeners unavailable)'
                        rows.append(label + partial)
                        rows.extend('  %s  %s  %s' % (pid, rec[0], ' '.join(rec[1:])) for pid, rec in pids.items())
                        if not pids:
                            rows.append('  No process reported')
                    except Problem:
                        rows.append(label + ' — process unavailable')
        return rows or ['No other terminal panes in scope']
