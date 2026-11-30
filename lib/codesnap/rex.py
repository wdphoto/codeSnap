"""Scope all calls to the originating Rex session. Never enumerate host processes."""
import json
import math
import os
from pathlib import Path
import subprocess
import time

from .scope import Problem
from .views import CARD_COLUMNS

CARD_GRID = (CARD_COLUMNS, 4)  # actual PTY columns (including the reserved last cell) and rows
CARD_FALLBACK = (.36, .25)  # no size-owning client to measure
DETAIL_HEIGHT = .82
FRAME = (2, 4)  # initial allowance for float padding/header; see opening_bounds in Lua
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


def origin_rect(window, origin):
    """The visible rect of the invoking block, not the pane that now has focus."""
    if not origin:
        raise Problem('Reload the codeSnap action and reopen: no originating block ID')
    for layer in window.get('layers', []):
        rect = leaf_rect(layer.get('layout'), origin)
        if rect:
            if origin in (window.get('tiled_zoomed_block_id'), window.get('zoomed_block_id')):
                return (0, 0, 1, 1)
            return tuple(rect)
    raise Problem('Not resizing: originating block left this window')


def cell_span(span, capacity, target, frame, current, actual):
    """Estimate from the origin; near the target, trim the measured cell error."""
    step = span / capacity  # one popup cell, in window-relative coordinates
    estimate = min(span, (target + frame) * step)
    if actual is not None and (abs(actual - target) <= frame or math.isclose(current, estimate, abs_tol=1e-6)):
        # When shrinking, account for the origin's own chrome so a one-row
        # reduction doesn't overshoot and hide the fourth line.
        unit = span / (capacity + frame) if actual > target else step
        trimmed = current + (target - actual) * unit
        if actual < target:
            trimmed = max(estimate, trimmed)  # a squeezed PTY can bottom out at one cell
        # A queued paint can report the right cell count for the previous bounds.
        # Keep an already-correct axis only if it also fits the origin estimate.
        if trimmed > 0 and abs(trimmed - estimate) <= (2 * frame + 1) * step:
            return min(span, trimmed)
    return estimate


def same_bounds(left, right):
    return all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(left, right))


def fitted_bounds(rect, expanded, columns, capacity, current, applied):
    x, y, w, h = rect
    # Without a shared size owner, expand vertically at the card's existing width.
    width, height = (current[2], DETAIL_HEIGHT) if expanded else CARD_FALLBACK
    if capacity:
        width = cell_span(w, capacity[0], columns, FRAME[0], current[2], applied[0])
        if not expanded:
            height = cell_span(h, capacity[1], CARD_GRID[1], FRAME[1], current[3], applied[1])
    width, height = min(w, width), min(h, height)
    return [x + (w - width)/2, y + (h - height)/2, width, height]


class Context:
    def __init__(self, session=None, window=None, block=None, call=request, hosted=False, origin=None):
        self.session, self.window = session, window
        self.block = block or os.getenv('REX_BLOCK')  # the helper's own block
        self.origin = origin  # the invoking block, independent of keyboard focus
        self.call, self.hosted = call, hosted
        self._layer_id = self._last_fit = self._refine = None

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

    def _measurement(self, expanded, observed):
        """Applied popup grid and independent origin capacity in the same cell units."""
        def grid(block):
            value = self.call('block', 'call', '-s', self.session, '-b', block, 'size')
            return value if isinstance(value, dict) else {}

        if not self.origin or not self.block:
            return None
        try:
            origin = grid(self.origin)
            if not origin.get('owner') or not origin.get('columns'):
                return None  # e.g. headless Rex: the default PTY size isn't a visible pane
            popup = grid(self.block)
        except Problem:
            return None
        if origin['owner'] != popup.get('owner'):
            return None
        axes = [('columns', 'cell_width_px')]
        if not expanded:
            axes.append(('rows', 'cell_height_px'))
        capacity, applied = [], []
        for key, metric in axes:
            size, visible = origin.get(key), popup.get(key)
            if not size or not visible:
                return None
            if origin.get(metric) and popup.get(metric):
                size *= origin[metric] / popup[metric]
            capacity.append(size)
            applied.append(visible)
        if observed is not None and tuple(applied) != observed:
            return None
        return origin['owner'], tuple(capacity), tuple(applied)

    def resize(self, expanded, *, columns=CARD_GRID[0], fit_grid=None):
        """Fit the target grid; passive overview adjustments only change width."""
        if not self.hosted:
            return  # standalone terminal: only change the rendering
        self.resolve()
        owner, capacity, applied = self._measurement(expanded, fit_grid) or (None, None, None)
        passive = fit_grid is not None
        if passive and not capacity:
            return  # don't replace a good layout with a guess
        # Validate placement *after* the reads, immediately before any layer write.
        window, = self.windows()
        rect = origin_rect(window, self.origin)
        for layer in window.get('layers', []):
            blocks = layer.get('blocks', [])
            if (layer.get('kind') == 'floating' and len(blocks) == 1
                    and blocks[0].get('block_id') == self.block and blocks[0].get('label') == LABEL
                    and self._layer_id in (None, layer['layer_id'])):
                self._layer_id = layer['layer_id']
                break
        else:
            raise Problem('Not resizing: this is not the original single-block codeSnap layer')

        signature = (expanded, columns, rect, owner, capacity)
        current = layer['bounds']
        echo = passive and signature == self._last_fit
        if passive and (layer.get('state') == 'minimized' or window.get('zoomed_block_id') == self.block):
            return
        if echo:
            # At most one trim when the last fitted bounds report a NEW grid.
            # A manual move, delayed old grid or client minimum isn't a reason
            # to keep issuing resizes on an unchanged origin.
            if not self._refine or not same_bounds(current, self._refine[0]) or applied == self._refine[1]:
                return
        self._refine = None
        measured = applied
        if not passive and capacity:
            # Keep a matching width across Enter without a one-cell jitter. When the target
            # changes, estimate afresh: a fast second Enter can beat the first client repaint.
            previous_columns = self._last_fit[1] if self._last_fit else CARD_GRID[0]
            measured = (columns if previous_columns == columns == applied[0] else None, None)
        bounds = fitted_bounds(rect, expanded, columns, capacity, current, measured)
        if passive and expanded:
            if current[1] < rect[1] - 1e-6 or current[1] + current[3] > rect[1] + rect[3] + 1e-6:
                return
            bounds[1], bounds[3] = current[1], current[3]  # overview's y/height are not auto-fitted
        if not same_bounds(current, bounds):
            self.call('api', 'call', '-s', self.session, 'session.resize_layer',
                      json.dumps({'layer_id': self._layer_id, 'bounds': bounds}))
            current = bounds
        if capacity and not echo:
            self._refine = (tuple(current), applied)
        self._last_fit = signature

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
