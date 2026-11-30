"""Four-line snapshot that expands in place into one scrollable overview."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import curses
import math
import os
import sys
import time

from . import __version__
from .repo import Worktree
from .rex import Context
from .scope import Problem
from .views import CARD_COLUMNS, breakdown_tables, card, cells, clean, clip, overview, overview_columns, report, title


DEFAULT_REFRESH = 60
RESIZE_SETTLE = .10  # coalesce a burst of PTY size changes


def refresh_seconds(value):
    seconds = int(value)
    if not 0 <= seconds <= 86400:
        raise argparse.ArgumentTypeError('refresh must be 0 to 86400 seconds (0 = manual only)')
    return seconds


def footer(is_git, scrollable, width):
    hints = ['Esc back']
    if scrollable:
        hints.append('↑↓ scroll')
    if is_git:
        hints.append('m mark')
    hints.extend(('r refresh', 's scope', 'q close'))
    while len(hints) > 1 and len('  ·  '.join(hints)) > width:
        hints.pop()
    if len(hints) == 1 and scrollable:
        for brief in ('Esc back · ↑↓', 'Esc ↑↓'):
            if cells(brief) <= width:
                return brief
    return clip('  ·  '.join(hints), width)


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
    period = refresh or math.inf  # refresh=0 disables the timer, not the initial read or r
    screen.keypad(True)
    pool = ThreadPoolExecutor(max_workers=2)
    scan = proc = snap = None
    processes = None
    expanded = wide = request_mark = False
    next_scan = next_proc = offset = 0
    fit_due, last_fit = math.inf, None
    table_source, tables, detail_columns = None, {}, CARD_COLUMNS
    anchor = None
    last_snap = last_processes = last_layout = None
    notice = error = ''

    def collect(mark):
        # Mark and scan in the same job: two workers must not race the worktree caches.
        note = ''
        if mark:
            try:
                repo.review()
            except (Problem, OSError) as e:
                note = 'Mark not saved: ' + str(e)
        return repo.snapshot(), note

    def fit_request(details):
        nonlocal table_source, tables, detail_columns
        if not details:
            return (width, height), CARD_COLUMNS
        # Measure the whole snapshot once, not the page being scrolled or the
        # latest process/dependency text. Enter can precede the first scan.
        if snap and snap['project'] is not table_source:
            table_source = snap['project']
            tables = breakdown_tables(table_source)
            detail_columns = overview_columns(tables)
        return (width,), detail_columns

    def draw(y, value, attr=curses.A_NORMAL):
        if 0 <= y < height and columns:
            try:
                screen.addstr(y, 0, clip(clean(value), columns), attr)
            except curses.error:
                pass  # a resize can race drawing; redraw at the new size on next tick

    try:
        while True:
            now = time.monotonic()
            if scan and scan.done():
                try:
                    snap, mark_notice = scan.result()
                    if mark_notice:
                        notice = mark_notice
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
                # A scope switch can finish before the previous Rex request returns.
                if expanded and pending_scope == wide:
                    processes = result
                    next_proc = min(next_proc, now + period)
                proc = None
            if expanded and proc is None and now >= next_proc:
                pending_scope = wide
                proc = pool.submit(process_rows, ctx, wide)
                next_proc = math.inf
            height, width = screen.getmaxyx()
            grid, target = fit_request(expanded)
            if ctx.hosted and (grid, target) != last_fit:
                last_fit, fit_due = (grid, target), now + RESIZE_SETTLE
            if now >= fit_due:
                fit_due = math.inf  # one attempt; never poll a missing origin or owner
                try:
                    ctx.resize(expanded, columns=target, fit_grid=grid)
                except Problem:
                    pass  # best effort; keep keys and width-aware text working
            columns = max(0, width - 1)  # don't wrap through the bottom-right cell
            page = max(0, height - 2)  # pinned title and one footer
            screen.erase()
            if expanded and snap:
                layout = (wide, columns)
                if snap is not last_snap or processes is not last_processes or layout != last_layout:
                    rows, headings = overview(snap, processes, wide, columns, tables=tables)
                    bold = set(headings.values())
                    last_snap, last_processes, last_layout = snap, processes, layout
                # Keep a jump at its heading across resizes and pending process
                # reads, but never scroll past the last full viewport.
                offset = max(0, min(headings.get(anchor, offset), len(rows) - page))
                draw(0, title(snap), curses.A_BOLD)
                for i, row in enumerate(rows[offset:offset + page], offset):
                    draw(i - offset + 1, row, curses.A_BOLD if i in bold else curses.A_NORMAL)
                if height >= 2:
                    hint = footer(snap['git'], len(rows) > page, columns)
                    draw(height-1, notice or error or hint, curses.A_BOLD if notice or error else curses.A_DIM)
            else:
                summary = card(snap, columns) if snap else [repo.root.name, 'Reading worktree…', '', '']
                if error:
                    summary = [summary[0], 'Snapshot unavailable', error, 'r retry · m new mark · q close']
                elif snap:
                    hint = '↵ details'
                    if not summary[3] and cells(hint) <= columns:
                        summary[3] = hint
                    elif cells(clean(summary[0])) + 2 + cells(hint) <= columns:
                        summary[0] += '  ' + hint  # never sacrifice repo/branch text for a hint
                if notice:
                    summary[3] = notice
                for i, row in enumerate(summary):
                    draw(i, row, curses.A_BOLD if i == 1 else curses.A_NORMAL)
            screen.refresh()
            # Block until input, a scheduled read, or the pending geometry fit.
            # Only use the short worker timeout while work is in flight.
            due = min(fit_due, next_scan if scan is None else math.inf,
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
                    request = fit_request(not expanded)
                    ctx.resize(not expanded, columns=request[1])
                    expanded = not expanded
                    last_fit = request
                    fit_due = math.inf  # explicit toggle just measured the current origin
                    next_proc = offset = 0
                    processes = anchor = None
                except Problem as exc:
                    notice = str(exc)
            elif expanded and k == ord('s'):
                wide = not wide
                processes, next_proc, anchor = None, 0, 'p'
            elif expanded and k in (ord('l'), ord('c'), ord('d'), ord('p')):
                anchor = chr(k)
            elif expanded and k in (curses.KEY_DOWN, curses.KEY_UP, curses.KEY_NPAGE, curses.KEY_PPAGE):
                anchor = None
                offset += {curses.KEY_DOWN: 1, curses.KEY_UP: -1, curses.KEY_NPAGE: page, curses.KEY_PPAGE: -page}[k]
            elif k == ord('r'):
                next_scan = next_proc = 0
            elif k == ord('m'):
                if snap and not snap['git']:
                    notice = 'Review marks need Git'
                else:
                    request_mark = True
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Show project size and changes since your last review. Enter expands the live card; q closes it.'
    )
    ap.add_argument('--version', action='version', version=f'codeSnap v{__version__}')
    ap.add_argument('--source', metavar='DIR', default=os.getcwd(),
                    help='directory to inspect (default: current directory; Git projects use the worktree root)')
    ap.add_argument('--once', action='store_true',
                    help='print a snapshot and exit (automatic when input or output is not a terminal)')
    ap.add_argument('--refresh', metavar='SECONDS', type=refresh_seconds, default=DEFAULT_REFRESH,
                    help='seconds between automatic reads (default: %(default)s; 0: manual only)')
    ap.add_argument('--details', action='store_true', help='include the expanded overview in a printed snapshot')
    ap.add_argument('--session-wide', action='store_true',
                    help='include Rex processes from all windows in the originating session with --details')
    # Private launcher contract: rex/codesnap.lua passes these for the hosted card.
    ap.add_argument('--session', help=argparse.SUPPRESS)
    ap.add_argument('--window', help=argparse.SUPPRESS)
    ap.add_argument('--hosted', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--origin-block', help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    try:
        repo = Worktree(args.source)
        ctx = Context(args.session, args.window, hosted=args.hosted, origin=args.origin_block)
        if args.once or not (sys.stdin.isatty() and sys.stdout.isatty()):
            snap = repo.snapshot()
            if args.details:
                rows = report(snap, process_rows(ctx, args.session_wide), args.session_wide)
            else:
                rows = card(snap)
            print('\n'.join(clean(row) for row in rows))
        else:
            curses.wrapper(interactive, repo, ctx, args.refresh)
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, Problem, ValueError, curses.error) as e:
        print('codeSnap: ' + clean(e), file=sys.stderr)
        return 1
