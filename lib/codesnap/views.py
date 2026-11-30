"""The compact snapshot and the single overview shared by curses and plain text."""
import time
import unicodedata


def clean(value):
    # Filenames and process labels are data, not terminal escape sequences.
    return ''.join(c if c.isprintable() else '?' for c in str(value))


def cells(text):
    if text.isascii():
        return len(text)
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1
               for c in text)


def clip(text, width):
    """Clip printable text in terminal cells, leaving room for the ellipsis."""
    if width <= 0:
        return ''
    if cells(text) <= width:
        return text
    used = 0
    for i, c in enumerate(text):
        used += cells(c)
        if used >= width:
            return text[:i] + '…'
    return text


def title(s):
    return s['repo'] + (' / ' + s['branch'] if s.get('branch') else '')


def project_line(view, width=None):
    t = view.total
    loc = ('partial · ' if view.issues else '') + f'{t.lines:,} LOC'
    files = f'{t.files:,} file' + ('' if t.files == 1 else 's')
    full = f'{loc} · {t.source:,} src · {files}'
    return f'{loc} · {files}' if width is not None and len(full) > width else full


def summary_lines(s, width=None):
    """Three body lines for the compact card; the overview skips any empty line."""
    size = project_line(s['project'], width)
    if not s['git']:
        return [size, 'Folder · Git history unavailable', '']
    if 'delta_error' in s:
        return [size, 'Changes unavailable:', s['delta_error']]
    if s.get('initial'):
        baseline = 'vs ' + (s['base'][:7] if s['base'] else 'empty tree')
    else:
        baseline = 'since ' + time.strftime('%H:%M', time.localtime(s['since']))
    delta = f"+{s['added']:,} −{s['removed']:,} lines · {baseline}"
    if s.get('delta_partial'):
        delta = 'partial · ' + delta
    counts = [f'{s[k]:,} {k}' for k in ('new', 'modified', 'deleted') if s[k]]
    if not counts:
        counts.append('No file changes counted' if s.get('delta_partial') else 'No file changes')
    n = s['commits']
    if n is None:
        counts.append('history diverged')
    elif n:
        counts.append(f'{n:,} commit' + ('' if n == 1 else 's'))
    return [size, delta, ' · '.join(counts)]


def card(s, width=None):
    return [title(s), *summary_lines(s, width)]


def by_size(groups):
    return sorted(groups.items(), key=lambda item: (-item[1].lines, item[0]))


def folder_entries(view):
    # Preorder keeps each branch together; only siblings compete on size.
    def visit(groups, parent, indent):
        for i, (name, size) in enumerate(by_size(groups), 1):
            last = i == len(groups)
            yield indent + ('└─ ' if last else '├─ ') + name, size
            path = parent + name
            children = view.subfolders.get(path)
            if children:
                yield from visit(children, path, indent + ('   ' if last else '│  '))

    return visit(view.folders, '', '')


def size_table(label, entries, total, width, name_room=12):
    # Name and LOC come first. Drop secondary columns rather than hiding names
    # off the right edge of a narrow pane. The text report keeps every column.
    rows = [(label, 'LOC', 'Files', 'Source', '%LOC')]
    for name, g in entries:
        share = 100 * g.lines / total if total else 0
        rows.append((clean(name), f'{g.lines:,}', f'{g.files:,}', f'{g.source:,}', f'{share:.1f}'))
    widths = [max(len(row[i]) for row in rows) for i in range(1, 5)]
    name_width = max(cells(row[0]) for row in rows)
    if width is None:
        name_width = min(name_width, 32)  # don't pad every row to one unusually long path
    else:
        while len(widths) > 1 and sum(w + 2 for w in widths) + min(name_width, name_room) > width:
            widths.pop()
        name_width = max(1, min(name_width, width - sum(w + 2 for w in widths)))
    for name, *values in rows:
        if width is not None:
            name = clip(name, name_width)
        yield name + ' ' * (name_width - cells(name)) + ''.join(
            '  ' + v.rjust(w) for v, w in zip(values, widths))


def dependency_rows(s):
    rows = []
    for path, deps in sorted(s['packages'].items()):
        if rows:
            rows.append('')
        rows.append(path)
        rows.extend('  %s  %s  %s' % (*k.split(':', 1), v) for k, v in sorted(deps.items()))
        if not deps:
            rows.append('  No direct declarations')
    if not rows:
        rows.append('No readable package.json in scope')
    if s['deps_changed']:
        rows += ['', 'Changed since mark:']
        rows.extend('  %s  %s%s' % (p, sign, dep) for p, sign, dep in s['deps_changed'])
    return rows


def overview(s, processes, session_wide, width=None):
    """One scroll buffer. Heading offsets style the rows and anchor optional jumps."""
    view = s['project']
    rows = [line for line in summary_lines(s, width) if line]
    headings = {'l': 0, 'c': 1}
    if s.get('touched'):
        rows += ['Touched packages:', *('  ' + p for p in s['touched'])]
    rows.extend('! Partial LOC: ' + issue for issue in view.issues)
    rows.extend('! ' + issue for issue in s['issues'])
    for label, groups in (('Folder', view.folders), ('Language', view.languages), ('Package', view.packages)):
        if not groups:
            continue
        rows.append('')
        headings[label] = len(rows)
        if width is not None and len(groups) == 1 and not (label == 'Folder' and view.subfolders):
            rows.append(f'{label}: {next(iter(groups))} (all files)')
        elif label == 'Folder':
            rows.extend(size_table('Folder tree', folder_entries(view), view.total.lines, width, name_room=20))
        else:
            rows.extend(size_table(label, by_size(groups), view.total.lines, width))
    if not view.total.files:
        rows.append('No text files counted.')
    if view.excluded:
        rows.append('Excluded: ' + ' · '.join(f'{n} {kind}' for kind, n in sorted(view.excluded.items())))

    rows.append('')
    headings['d'] = len(rows)
    rows += ['Direct dependencies', *dependency_rows(s)]
    rows.append('')
    headings['p'] = len(rows)
    scope = 'entire originating session' if session_wide else 'originating window'
    rows += ['Processes · ' + scope, *(processes if processes is not None else ['Reading Rex…'])]
    return rows, headings


def report(s, processes, session_wide):
    rows, _ = overview(s, processes, session_wide)
    return [title(s), *rows]
