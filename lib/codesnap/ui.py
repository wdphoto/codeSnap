"""Four-line card, with a scrollable detail view in the same terminal."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import curses
import math
import os
from pathlib import Path
import sys
import time

from .repo import Problem, Worktree
from .rex import Context


DEFAULT_REFRESH = 60


def refresh_seconds(value):
    seconds = int(value)
    if not 0 <= seconds <= 86400:
        raise argparse.ArgumentTypeError('refresh must be 0 to 86400 seconds (0 = manual only)')
    return seconds


def clean(value):
    return ''.join(c if c.isprintable() else '?' for c in str(value))


def card(s):
    header = 'codeSnap · ' + s['repo']
    if not s['git']:
        return [header, 'Folder · no Git worktree', 'Δ / commits unavailable',
                ('%d npm packages' % len(s['packages'])) + (' · partial' if s['issues'] else '') + '  ↵ details']
    scope = s.get('base')
    since = time.strftime('%H:%M', time.localtime(s['since']))
    comp = 'vs ' + (scope[:7] if scope else 'empty tree') if s.get('initial') else 'since ' + since
    delta = '+%d −%d · %s%s' % (s['added'], s['removed'], comp, ' · partial' if s['issues'] else '')
    count = '%d new · %d mod' % (s['new'], s['modified'])
    if s['deleted']:
        count += ' · %d del' % s['deleted']
    n = s['commits']
    count += ' · ' + ('history diverged' if n is None else '%d commit%s' % (n, '' if n == 1 else 's'))
    touched = ', '.join(s['repo'] if n == '.' else Path(n).name for n in s['touched'][:2])
    if len(s['touched']) > 2:
        touched += ' +%d' % (len(s['touched']) - 2)
    changes = s['deps_changed']
    dep = (changes[0][1] + changes[0][2].split(':', 1)[1] + (' +%d more' % (len(changes)-1) if len(changes)>1 else '')) if changes else ''
    return [header + ' / ' + s['branch'], delta, count, ' · '.join(x for x in (touched, dep) if x) or '↵ dependencies / processes']


def details(s, processes, session_wide):
    rows = ['DEPENDENCIES · direct package.json declarations']
    if not s['packages']:
        rows.append('  No readable package.json in scope')
    for path, deps in sorted(s['packages'].items()):
        rows.append(path)
        rows.extend('  %s  %s  %s' % (*k.split(':', 1), v) for k, v in sorted(deps.items()))
        if not deps:
            rows.append('  No direct declarations')
    if s['deps_changed']:
        rows.append('Changed since mark:')
        rows.extend('  %s  %s%s' % (p, sign, dep) for p, sign, dep in s['deps_changed'])
    rows.extend('! ' + i for i in s['issues'])
    rows.append('')
    process_offset = len(rows)
    rows.append('PROCESSES · ' + ('entire originating session' if session_wide else 'originating window'))
    rows.extend(processes)
    return rows, process_offset


def process_rows(ctx, wide):
    try:
        return ctx.processes(wide)
    except (OSError, Problem) as e:
        return ['Unavailable: ' + str(e)]


def interactive(screen, repo, ctx, refresh=DEFAULT_REFRESH):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    period = refresh or math.inf
    screen.keypad(True)
    pool = ThreadPoolExecutor(max_workers=2)
    scan = proc = snap = None
    processes = []
    expanded = wide = request_mark = False
    next_scan = next_proc = 0
    offset = process_offset = 0
    notice = error = ''

    def collect(mark):
        if mark:
            repo.review()
        return repo.snapshot()

    def draw(y, value, bold=False):
        if 0 <= y < height and width > 1:
            try:
                screen.addnstr(y, 0, clean(value), width-1, curses.A_BOLD if bold else curses.A_NORMAL)
            except curses.error:
                pass  # a resize can race drawing; redraw at the new size on next tick

    try:
        while True:
            now = time.monotonic()
            if scan and scan.done():
                try:
                    snap = scan.result()
                    error = ''
                except (Problem, OSError, ValueError) as e:
                    error = str(e)
                scan = None
                # Preserve a manual refresh requested during the in-flight read.
                next_scan = min(next_scan, now + period)
            if scan is None and (request_mark or now >= next_scan):
                scan = pool.submit(collect, request_mark)
                next_scan = math.inf
                request_mark = False
            if proc and proc.done():
                result = proc.result()
                if expanded and pending_scope == wide:
                    processes = result
                    next_proc = min(next_proc, now + period)
                proc = None
            if expanded and proc is None and now >= next_proc:
                pending_scope = wide
                proc = pool.submit(process_rows, ctx, wide)
                next_proc = math.inf
            height, width = screen.getmaxyx()
            screen.erase()
            summary = card(snap) if snap else ['codeSnap · ' + repo.root.name, 'Reading worktree…', '', '']
            if error:
                summary = [summary[0], 'Snapshot unavailable', error, 'r retry · m new mark · q close']
            if expanded and snap:
                rows, process_offset = details(snap, processes or ['Reading Rex…'], wide)
                page = max(1, height-3)
                offset = max(0, min(offset, max(0, len(rows)-page)))
                draw(0, summary[0] + '    ' + summary[1], True)
                for i, row in enumerate(rows[offset:offset+page]):
                    draw(i+1, row, row.startswith(('DEPENDENCIES ·', 'PROCESSES ·')))
                draw(height-2, notice or error or 'd deps · p processes · s window/session · ↑↓ scroll')
                draw(height-1, 'Esc collapse · m mark · r refresh · q close')
            else:
                if notice:
                    summary[3] = notice
                for i, row in enumerate(summary):
                    draw(i, row, i < 2)
            screen.refresh()
            # When idle, block for a key/resize or the next scheduled read. Only
            # wake early to collect an outstanding worker's result.
            due = min(next_scan if scan is None else math.inf,
                      next_proc if expanded and proc is None else math.inf)
            wait = max(0.0, due - time.monotonic())
            if scan or proc:
                wait = min(wait, 0.14)
            screen.timeout(-1 if math.isinf(wait) else math.ceil(wait * 1000))
            k = screen.getch()
            if k in (-1, curses.KEY_RESIZE):
                continue
            notice = ''
            if k == ord('q') or (k == 27 and not expanded):
                break
            if k in (10, 13, curses.KEY_ENTER, ord('e'), 27):
                try:
                    ctx.resize(not expanded)
                    expanded = not expanded
                    next_proc = offset = 0
                    processes = []
                except Problem as exc:
                    notice = str(exc)
            elif expanded and k == ord('s'):
                wide = not wide
                next_proc = 0
                processes = []
                offset = process_offset
            elif expanded and k in (ord('p'), ord('d')):
                offset = process_offset if k == ord('p') else 0
            elif expanded and k in (curses.KEY_DOWN, curses.KEY_UP, curses.KEY_NPAGE, curses.KEY_PPAGE):
                offset += {curses.KEY_DOWN: 1, curses.KEY_UP: -1, curses.KEY_NPAGE: height-3, curses.KEY_PPAGE: 3-height}[k]
            elif k == ord('r'):
                next_scan = next_proc = 0
            elif k == ord('m'):
                request_mark = True
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description='codeSnap live worktree card (Enter expands, q closes).')
    ap.add_argument('--source', default=os.getcwd(), help='path on the host running the terminal')
    ap.add_argument('--once', action='store_true', help='print a snapshot instead of starting the live card')
    ap.add_argument('--refresh', metavar='SECONDS', type=refresh_seconds, default=DEFAULT_REFRESH,
                    help='seconds between automatic reads (default: %(default)s; 0: manual only)')
    ap.add_argument('--details', action='store_true', help='include dependencies and Rex processes with --once')
    ap.add_argument('--session-wide', action='store_true', help='include all windows with --once --details')
    ap.add_argument('--session', help=argparse.SUPPRESS)
    ap.add_argument('--window', help=argparse.SUPPRESS)
    ap.add_argument('--hosted', action='store_true', help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    try:
        repo = Worktree(args.source)
        ctx = Context(args.session, args.window, hosted=args.hosted)
        if args.once or not (sys.stdin.isatty() and sys.stdout.isatty()):
            snap = repo.snapshot()
            rows = card(snap)
            if args.details:
                rows += [''] + details(snap, process_rows(ctx, args.session_wide), args.session_wide)[0]
            print('\n'.join(clean(row) for row in rows))
        else:
            curses.wrapper(interactive, repo, ctx, args.refresh)
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, Problem, ValueError, curses.error) as e:
        print('codeSnap: ' + clean(e), file=sys.stderr)
        return 1
