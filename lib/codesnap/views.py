"""The compact snapshot and the single overview shared by curses and plain text."""
import time
import unicodedata


CARD_COLUMNS = 44
MAX_OVERVIEW_COLUMNS = 52  # at most eight more than compact, including curses' reserved last cell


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


def fit_counts(width, *forms, partial=False):
    """Drop whole fields/labels, never print the left half of a count or a hash."""
    if width is None:
        return forms[0]  # plain-text output always keeps the complete line
    for text in forms:
        if cells(text) <= width:
            return text
    return clip('partial: widen pane' if partial else 'Widen pane', width)


def project_line(view, width=None):
    t = view.total
    loc = f'{t.lines:,} LOC'
    files = f'{t.files:,} file' + ('' if t.files == 1 else 's')
    flag = 'partial · ' if view.issues else ''
    short = 'partial ' if view.issues else ''
    return fit_counts(width, f'{flag}{loc} · {t.source:,} src · {files}', f'{flag}{loc} · {files}',
                      f'{short}{loc} {files}', f'{short}{loc} {t.files:,}f', partial=bool(view.issues))


def file_changes(s, width):
    full, short, packed = [], [], []
    for key, label, initial in [('new', 'new', 'N'), ('modified', 'mod', 'M'), ('deleted', 'del', 'D')]:
        if s[key]:
            full.append(f'{s[key]:,} {key}')
            short.append(f'{s[key]:,} {label}')
            packed.append(f'{s[key]:,}{initial}')
    partial = s.get('delta_partial')
    if not full:
        full.append('No file changes counted' if partial else 'No file changes')
        short.append('0 counted' if partial else '0 files changed')
        packed.append('0 counted' if partial else '0 changed')
    commits, brief = [], []
    n = s['commits']
    if n is None:
        commits, brief = ['history diverged'], ['diverged']
    elif n:
        commits, brief = [f'{n:,} commit' + ('' if n == 1 else 's')], [f'{n:,}c']
    return fit_counts(width, ' · '.join(full + commits), ' · '.join(short + brief), ' · '.join(short),
                      ' '.join(packed + brief), ' '.join(packed), partial=partial)


def summary_lines(s, width=None):
    """Three body lines for the compact card; the overview skips any empty line."""
    size = project_line(s['project'], width)
    if not s['git']:
        return [size, fit_counts(width, 'Folder · Git history unavailable', 'No Git history', 'No Git'), '']
    if 'delta_error' in s:
        return [size, fit_counts(width, 'Changes unavailable:', 'Delta unavailable', 'Unavailable'), s['delta_error']]
    if s.get('initial'):
        baseline = 'vs ' + (s['base'][:7] if s['base'] else 'empty tree')
    else:
        baseline = 'since ' + time.strftime('%H:%M', time.localtime(s['since']))
    signed = f"+{s['added']:,} −{s['removed']:,}"
    partial = s.get('delta_partial')
    full = ('partial · ' if partial else '') + f'{signed} lines · {baseline}'
    compact = ('partial ' if partial else '') + signed
    return [size, fit_counts(width, full, f'{compact} {baseline}', compact, partial=partial), file_changes(s, width)]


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


class SizeTable:
    """Measure once per snapshot. Sizing and drawing use the same column choices."""

    def __init__(self, label, entries, total, name_room=12, summary=None):
        self.summary = summary  # interactive single-group caption; print still gets the full table
        self.rows = [(label, 'LOC', 'Files', 'Source', '%LOC')]
        for name, g in entries:
            share = 100 * g.lines / total if total else 0
            self.rows.append((clean(name), f'{g.lines:,}', f'{g.files:,}', f'{g.source:,}', f'{share:.1f}'))
        self.widths = [max(len(row[i]) for row in self.rows) + 2 for i in range(1, 5)]  # two-cell gaps
        self.name_width = max(cells(row[0]) for row in self.rows)
        self.name_room = min(self.name_width, name_room)

    def numeric_columns(self, width):
        widths = self.widths
        while len(widths) > 1 and sum(widths) + self.name_room > width:
            widths = widths[:-1]  # keep name + LOC; drop secondary columns from the right
        return widths

    def useful_width(self, limit):
        # Don't buy space for a long path, or for a column that wouldn't fit even at the cap.
        return 0 if self.summary else min(limit, self.name_room + sum(self.numeric_columns(limit)))

    def render(self, width):
        if width is None:
            widths = self.widths
            name_width = min(self.name_width, 32)  # don't pad every row to one unusually long path
        elif self.summary:
            yield self.summary
            return
        else:
            widths = self.numeric_columns(width)
            if widths[0] + 1 > width:
                # Even name + aligned LOC won't fit. Never clip a count to a plausible prefix.
                for name, loc, *_ in self.rows:
                    room = width - len(loc) - 1
                    yield clip(name, room) + ' ' + loc if room > 0 else clip('Widen pane', width)
                return
            name_width = max(1, min(self.name_width, width - sum(widths)))
        for name, *values in self.rows:
            if width is not None:
                name = clip(name, name_width)
            yield name + ' ' * (name_width - cells(name)) + ''.join(v.rjust(w) for v, w in zip(values, widths))


def breakdown_tables(view):
    tables = {}
    for label, groups in (('Folder', view.folders), ('Language', view.languages), ('Package', view.packages)):
        if not groups:
            continue
        tree = label == 'Folder'
        single = len(groups) == 1 and not (tree and view.subfolders)
        # Sixteen name cells leave room for tree indentation AND the usual numeric fields at 44.
        tables[label] = SizeTable('Folder tree' if tree else label, folder_entries(view) if tree else by_size(groups),
                                  view.total.lines, name_room=16 if tree else 12,
                                  summary=f'{label}: {next(iter(groups))} (all files)' if single else None)
    return tables


def overview_columns(tables):
    """Smallest PTY width that keeps the numeric columns we'd show at the cap."""
    useful = max((t.useful_width(MAX_OVERVIEW_COLUMNS - 1) for t in tables.values()), default=0)
    return max(CARD_COLUMNS, useful + 1)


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


def overview(s, processes, session_wide, width=None, *, tables=None):
    """One scroll buffer. Heading offsets style the rows and anchor optional jumps."""
    view = s['project']
    rows = [line for line in summary_lines(s, width) if line]
    headings = {'l': 0, 'c': 1}
    if s.get('touched'):
        rows += ['Touched packages:', *('  ' + p for p in s['touched'])]
    rows.extend('! Partial LOC: ' + issue for issue in view.issues)
    rows.extend('! ' + issue for issue in s['issues'])
    if tables is None:
        tables = breakdown_tables(view)
    for label, table in tables.items():
        rows.append('')
        headings[label] = len(rows)
        rows.extend(table.render(width))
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
