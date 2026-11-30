"""Scope all calls to the originating Rex session. Never enumerate host processes."""
import json
import os
from pathlib import Path
import subprocess
import time

from .scope import Problem

CARD_SIZE = (.36, .25)  # also used for the initial new_layer in rex/codesnap.lua
DETAIL_SIZE = (.75, .82)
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


def leaf_rect(node, block_id):
    if node:
        if node.get('block_id') == block_id:
            return node['rect']
        split = node.get('split')
        if split:
            return leaf_rect(split['before'], block_id) or leaf_rect(split['after'], block_id)
    return None


def centered_bounds(window, origin, size):
    """Resize within the origin's current rect. The Lua action handles initial placement."""
    if not origin:
        raise Problem('Reload the codeSnap action and reopen: no originating block ID')
    for layer in window.get('layers', []):
        rect = leaf_rect(layer.get('layout'), origin)
        if rect:
            x, y, w, h = rect
            if origin in (window.get('tiled_zoomed_block_id'), window.get('zoomed_block_id')):
                x, y, w, h = 0, 0, 1, 1
            width, height = min(w, size[0]), min(h, size[1])
            return [x + (w - width)/2, y + (h - height)/2, width, height]
    raise Problem('Not resizing: originating block left this window')


class Context:
    def __init__(self, session=None, window=None, block=None, call=request, hosted=False, origin=None):
        self.session, self.window = session, window
        self.block = block or os.getenv('REX_BLOCK')  # the helper's own block
        self.origin = origin  # the invoking block, independent of keyboard focus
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

    def windows(self, session_wide=False):
        """Even the session-wide view is valid only while it contains our origin window."""
        self.resolve()
        view = self.call('api', 'call', '-s', self.session, 'session.view')
        if view.get('session_id') == self.session:
            for window in view.get('windows', []):
                if window['window_id'] == self.window:
                    return view['windows'] if session_wide else [window]
        raise Problem('Originating window left this session')

    def resize(self, expanded):
        if not self.hosted:
            return  # standalone terminal: only change the rendering
        window, = self.windows()
        for layer in window.get('layers', []):
            blocks = layer.get('blocks', [])
            if (layer.get('kind') == 'floating' and len(blocks) == 1
                    and blocks[0].get('block_id') == self.block and blocks[0].get('label') == LABEL):
                bounds = centered_bounds(window, self.origin, DETAIL_SIZE if expanded else CARD_SIZE)
                self.call('api', 'call', '-s', self.session, 'session.resize_layer',
                          json.dumps({'layer_id': layer['layer_id'], 'bounds': bounds}))
                return
        raise Problem('Not resizing: this is not the original single-block codeSnap layer')

    def _pane_rows(self, bid, label):
        def read(method):
            return self.call('block', 'call', '-s', self.session, '-b', bid, method)

        proc = read('process')
        if proc.get('last_exit') is not None and not proc.get('foreground') and not proc.get('child'):
            return [label + ' — exited']

        # Rex can report the same PID as foreground, ancestor, child and listener.
        # Keep its most immediate role, then attach any listening ports to that row.
        pids = {}
        chain = [('foreground', proc.get('foreground'))]
        chain.extend(('parent', parent) for parent in proc.get('ancestors', []))
        chain.append(('child', proc.get('child')))
        for role, p in chain:
            if p and p.get('pid'):
                name = Path(p.get('script') or p.get('name') or '?').name
                pids.setdefault(p['pid'], [name, role])

        try:
            listeners = read('ports')
            partial = listeners.get('status') != 'ok' or listeners.get('truncated')
            suffix = ' (listener list partial)' if partial else ''
            names = {p['pid']: p.get('name') or '?' for p in listeners.get('processes', [])}
            for port in listeners.get('ports', []):
                pid = port.get('pid')
                if pid:
                    item = pids.setdefault(pid, [names.get(pid, '?'), 'listener'])
                    tag = ':' + str(port['port'])
                    if tag not in item[2:]:
                        item.append(tag)
        except Problem:
            suffix = ' (listeners unavailable)'  # keep process data even if ports failed
        rows = [f"  {pid}  {name}  {' '.join(tags)}" for pid, (name, *tags) in pids.items()]
        return [label + suffix] + (rows or ['  No process reported'])

    def processes(self, session_wide=False):
        rows, seen = [], set()
        windows = self.windows(session_wide)
        deadline = time.monotonic() + 3
        for window in windows:
            blocks = (b for layer in window.get('layers', []) for b in layer.get('blocks', []))
            for block in blocks:
                bid = block['block_id']
                if block.get('creator_name') != TERMINAL or bid in seen or (self.hosted and bid == self.block):
                    continue
                if len(seen) >= 24 or time.monotonic() > deadline:
                    return rows + ['… partial: pane/time limit']
                seen.add(bid)
                label = '%s / %s' % (window.get('label') or window['window_id'][-8:], block.get('label') or bid[-8:])
                try:
                    rows.extend(self._pane_rows(bid, label))
                except Problem:
                    rows.append(label + ' — process unavailable')
        return rows or ['No other terminal panes in scope']
