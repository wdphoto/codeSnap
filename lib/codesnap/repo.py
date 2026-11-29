"""Read a worktree and compare it with a private, per-worktree review mark."""
import difflib
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .project import ProjectScanner, nearest_package
from .scope import (GIT_EXCLUDES, MAX_FILE, GitListing, Problem, allowed, checked_path,
                    file_stamp, folder_inventory, git_argv, git_inventory, regular, require_path_slot)


MANIFEST_BUDGET = 4 * 1024 * 1024
UNTRACKED_BUDGET = 16 * 1024 * 1024
MAX_MARK_BYTES = 4_000_000
MAX_DIRTY_FILES = 500
SECTIONS = {'dependencies': 'runtime', 'devDependencies': 'dev',
            'peerDependencies': 'peer', 'optionalDependencies': 'optional'}


def declarations(data):
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError('expected a JSON object')
    deps = {}
    for field, kind in SECTIONS.items():
        items = obj.get(field, {})
        if not isinstance(items, dict) or not all(isinstance(v, str) for v in items.values()):
            raise ValueError('invalid ' + field)
        deps.update({kind + ':' + k: v for k, v in items.items()})
    return deps


def dep_hashes(deps):
    # Specifiers can be private URLs. Persist only the names/kinds and spec fingerprints.
    return {k: hashlib.sha256(v.encode('utf-8', 'surrogatepass')).hexdigest() for k, v in deps.items()}


def diff_binary(data):
    # Use a Git-style NUL-prefix check for deltas. Project LOC uses its own text policy.
    return b'\0' in data[:8192]


def fingerprint(data):
    if data is None:
        return None  # absent at the mark, not an empty file
    rows = None
    if not diff_binary(data):
        if data.count(b'\n') > 40000:
            raise Problem('too many lines for dirty checkpoint')
        # Iterate LF records *with* terminators: adding a final newline changes a Git line.
        rows = [hashlib.blake2b(row, digest_size=12).hexdigest() for row in BytesIO(data)]
    return {'sha': hashlib.sha256(data).hexdigest(), 'lines': rows}


def decode_mark(raw):
    """Validate once on load, before a damaged checkpoint reaches the diff or the UI."""
    mark = json.loads(raw)
    if not isinstance(mark, dict) or mark.get('version') != 1:
        raise ValueError('unsupported checkpoint')
    base, files = mark['head'], mark['files']
    if base is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', base):
        raise ValueError('invalid base commit')
    if type(mark['time']) not in (int, float):
        raise ValueError('invalid checkpoint time')
    time.localtime(mark['time'])  # the card displays local time; reject out-of-range values here
    if not isinstance(files, dict) or len(files) > MAX_DIRTY_FILES:
        raise ValueError('invalid dirty file list')
    for name, fp in files.items():
        if not allowed(name):
            raise ValueError('invalid checkpoint path')
        if fp is None:
            continue
        if not isinstance(fp, dict) or not re.fullmatch(r'[0-9a-f]{64}', fp['sha']):
            raise ValueError('invalid file fingerprint')
        rows, deps = fp['lines'], fp.get('dep_hashes', {})
        if rows is not None and not (isinstance(rows, list) and all(isinstance(row, str) for row in rows)):
            raise ValueError('invalid line fingerprints')
        if not isinstance(deps, dict) or not all(isinstance(spec, str) for spec in deps.values()):
            raise ValueError('invalid dependency fingerprints')
    return mark


def compare(before, after):
    if (before is None and after is None) or (before and after and before['sha'] == after['sha']):
        return None
    kind = 'A' if before is None else 'D' if after is None else 'M'
    a, b = (x['lines'] if x is not None else [] for x in (before, after))
    if a is None or b is None:
        return kind, 0, 0  # binary files affect file counts, not text lines
    same = sum(m.size for m in difflib.SequenceMatcher(None, a, b).get_matching_blocks())
    return kind, len(b) - same, len(a) - same


def run_git(root, *args, optional=False, config=()):
    try:
        p = subprocess.run(git_argv(root, *args, config=config), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
    except FileNotFoundError as e:
        if optional:
            return None  # a plain folder can be measured without the Git executable
        raise Problem('Git unavailable') from e
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem('Git unavailable or timed out') from e
    if p.returncode and not optional:
        raise Problem(os.fsdecode(p.stderr).strip()[:220] or 'Git read failed')
    return None if p.returncode else p.stdout


def paths(raw):
    return [os.fsdecode(p) for p in raw.split(b'\0') if p]


def unpack_diff(records, listing):
    """Git emits raw headers + paths first, then numstat fields. No renames or patches."""
    entries = iter(records)
    rows = {}
    try:
        for rec in entries:
            if not rec:
                continue
            if rec.startswith(b':'):
                old, new, _, _, status = rec[1:].split()
                raw_path = next(entries)  # this field is a path, even if it starts with ':'
                if not raw_path:
                    raise ValueError('missing raw path')
                if b'160000' not in (old, new):
                    name = listing.path(raw_path)
                    if name is not None:
                        kind = status.decode()
                        rows[name] = (kind if kind in ('A', 'D') else 'M', 0, 0)
            else:
                a, d, raw_path = rec.split(b'\t', 2)  # later tabs belong to the name
                if not raw_path:
                    raise ValueError('missing numstat path')
                if a == d == b'-':  # binary: a file change, not a line change
                    added = removed = 0
                elif a.isdigit() and d.isdigit():
                    added, removed = int(a), int(d)
                else:
                    raise ValueError('invalid line counts')
                name = os.fsdecode(raw_path)
                if name in rows:
                    rows[name] = (rows[name][0], added, removed)
    except (StopIteration, ValueError) as e:
        raise Problem('Malformed Git diff listing') from e
    return rows


def change_listing(root, base, config):
    listing = GitListing(root, config)
    with listing.records('diff', '--raw', '--numstat', '-z', '--no-renames', '--no-ext-diff',
                         '--no-textconv', '--ignore-submodules=all', base, '--', *GIT_EXCLUDES) as records:
        rows = unpack_diff(records, listing)
    with listing.records('ls-files', '-z', '--others', '--exclude-standard', '--', *GIT_EXCLUDES) as records:
        # Preserve Git order for the content budget. An index deletion may also
        # be untracked on disk: listing.path charges that name only once.
        others = dict.fromkeys(name for raw in records if (name := listing.path(raw)) is not None)
    return rows, others


class Worktree:
    def __init__(self, source, state=None):
        self.root = Path(source).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise Problem('source is not a directory')
        raw = run_git(self.root, 'rev-parse', '--show-toplevel', optional=True)
        self.git = bool(raw)
        self.manifest_cache = {}
        self.project = ProjectScanner()
        self.mark = self.history_error = None
        if not self.git:
            return
        self.root = Path(os.fsdecode(raw.removesuffix(b'\n'))).resolve()
        try:
            self._open_history(state)
        except (Problem, OSError) as e:
            self.history_error = str(e)  # a broken checkpoint must not hide today's project size

    def _open_history(self, state):
        state_home = state or os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state'
        state = (Path(state_home) / 'codesnap').resolve()
        if state.is_relative_to(self.root):
            raise Problem('checkpoint directory must be outside the inspected worktree')
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()
        self.mark_path = state/(key + '.json')
        # Git can otherwise invoke configured clean filters even during a diff.
        keys = run_git(self.root, 'config', '-z', '--name-only', '--get-regexp', r'^filter\..*\.(clean|process|required)$', optional=True) or b''
        self.config = [v for k in paths(keys) for v in ('-c', k + ('=false' if k.endswith('.required') else '='))]
        raw = regular(state, self.mark_path.name, MAX_MARK_BYTES)
        if raw is None:
            self.save(self.head(), {}, initial=True)
            return
        try:
            self.mark = decode_mark(raw)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as e:
            raise Problem('unreadable checkpoint: ' + str(self.mark_path)) from e

    def cmd(self, *args, optional=False):
        return run_git(self.root, *args, config=self.config, optional=optional)

    def head(self):
        raw = self.cmd('rev-parse', '--verify', '--quiet', 'HEAD', optional=True)
        return raw.strip().decode() if raw else None

    def commits_since(self, base, head):
        # Zero means no new commits. None means the mark is not on this history.
        if not head:
            return None if base else 0
        if base and self.cmd('merge-base', '--is-ancestor', base, head, optional=True) is None:
            return None
        return int(self.cmd('rev-list', '--count', f'{base}..{head}' if base else head))

    def save(self, head, files, initial=False):
        mark = {'version': 1, 'head': head, 'initial': initial, 'time': time.time(), 'files': files}
        data = json.dumps(mark, separators=(',', ':')).encode()
        if len(data) > MAX_MARK_BYTES:
            raise Problem('checkpoint too large; previous mark kept')
        fd, tmp = tempfile.mkstemp(dir=self.mark_path.parent)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            os.replace(tmp, self.mark_path)
        finally:
            Path(tmp).unlink(missing_ok=True)
        self.mark = mark

    def blob(self, head, name):
        if not head:
            return None
        spec = head + ':' + name
        n = self.cmd('cat-file', '-s', spec, optional=True)
        if n is None:
            return None
        if int(n) > MAX_FILE:
            raise Problem('oversize base file')
        return self.cmd('cat-file', 'blob', spec)

    def changes(self, head):
        # In an unborn repository diff against Git's empty tree, without writing an object.
        base = head or self.cmd('hash-object', '-t', 'tree', '--stdin').strip().decode()
        # Finish both listings before reading any untracked bodies. An incomplete
        # raw/numstat pair must never turn into a plausible-looking zero.
        rows, others = change_listing(self.root, base, self.config)
        skipped = 0
        remaining = UNTRACKED_BUDGET
        for name in others:
            try:
                data = regular(self.root, name, min(MAX_FILE, remaining))
                if data is None:
                    continue
                remaining -= len(data)
                if name in rows:  # removed from index, still on disk at the same path
                    delta = compare(fingerprint(self.blob(head, name)), fingerprint(data))
                    if delta:
                        rows[name] = delta
                    else:
                        del rows[name]
                else:
                    count = 0 if diff_binary(data) else data.count(b'\n') + bool(data and not data.endswith(b'\n'))
                    rows[name] = ('A', count, 0)
            except (OSError, Problem):
                rows.setdefault(name, ('A', 0, 0))
                skipped += 1
        return rows, skipped

    def review(self):
        if not self.git or self.history_error:
            raise Problem(self.history_error or 'not a Git worktree')
        head = self.head()
        rows, skips = self.changes(head)
        if skips or len(rows) > MAX_DIRTY_FILES:
            raise Problem('incomplete or too large; previous mark kept')
        files = {}
        size = line_count = 0
        for path in rows:
            data = regular(self.root, path)
            size += len(data or b'')
            line_count += (data or b'').count(b'\n')
            if size > MAX_FILE * 2 or line_count > 80000:
                raise Problem('dirty checkpoint too large; previous mark kept')
            fp = fingerprint(data)
            if fp and Path(path).name == 'package.json':
                try:
                    fp['dep_hashes'] = dep_hashes(declarations(data))
                except (ValueError, UnicodeError):
                    pass
            files[path] = fp
        if self.head() != head:
            raise Problem('HEAD moved; retry mark')
        self.save(head, files)

    def packages(self, inventory):
        names = sorted(n for n in inventory.names if n.rsplit('/', 1)[-1] == 'package.json')
        result, issues, cache = {}, [], {}
        remaining = MANIFEST_BUDGET
        limited = 0
        for path in names[:128]:
            try:
                st = checked_path(self.root, path).lstat()
                key = (path, file_stamp(st))
                if key in self.manifest_cache:
                    result[path] = self.manifest_cache[key]
                else:
                    if st.st_size > remaining and st.st_size <= MAX_FILE:
                        limited += 1
                        continue
                    data = regular(self.root, path, min(MAX_FILE, remaining))
                    if data is None:
                        continue
                    remaining -= len(data)
                    result[path] = declarations(data)
                cache[key] = result[path]
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError, RuntimeError, Problem):
                issues.append('Cannot read ' + path)
        self.manifest_cache = cache
        if len(names) > 128:
            issues.append('Package list limited to 128 manifests')
        if limited:
            issues.append(f'{limited} package manifests over the read budget')
        if inventory.issues:
            issues.append('Package list based on a partial inventory')
        return result, issues

    def snapshot(self):
        inventory = git_inventory(self.root) if self.git else folder_inventory(self.root)
        packages, issues = self.packages(inventory)
        snap = {'repo': self.root.name, 'root': str(self.root), 'git': self.git,
                'project': self.project.scan(self.root, inventory, packages),
                'packages': packages, 'issues': issues, 'touched': [], 'deps_changed': []}
        if self.history_error:
            snap['delta_error'] = self.history_error
        elif self.git:
            try:
                self._delta(snap)
            except (OSError, Problem) as e:
                snap['delta_error'] = str(e)
        return snap

    def _delta(self, snap):
        packages, issues = snap['packages'], snap['issues']
        base = self.mark['head']
        rows, skipped = self.changes(base)
        marked = self.mark['files']
        # Git compares against a commit. For paths dirty at the mark, replace Git's
        # row with a comparison to what the reviewer actually saw on disk.
        for path, before in marked.items():
            try:
                after = fingerprint(regular(self.root, path))
                delta = compare(before, after)
            except (OSError, Problem):
                skipped += 1
                delta = None
            if delta:
                # A mark-only path can be absent from both Git listings.
                require_path_slot(rows, path)
                rows[path] = delta
            else:
                rows.pop(path, None)
        if skipped:
            issues.append('Partial totals: %d unreadable/oversize paths' % skipped)
        # A removed manifest is still a touched package boundary, even though it
        # cannot own files in today's LOC table.
        boundaries = {Path(p).parent for p in packages}
        boundaries.update(p.parent for p in map(Path, rows) if p.name == 'package.json')
        touched = set()
        for path in rows:
            owner = nearest_package(Path(path), boundaries)
            if owner is not None:
                touched.add(owner)
            if Path(path).name != 'package.json':
                continue
            try:
                if path in marked:
                    before = {} if marked[path] is None else marked[path]['dep_hashes']
                else:
                    raw = self.blob(base, path)
                    before = declarations(raw) if raw is not None else {}
                if path not in packages and (self.root/path).exists():
                    continue  # an unreadable manifest isn't a dependency removal
                after = packages.get(path, {})
                if path in marked:
                    after = dep_hashes(after)
                for dep in sorted(before.keys() | after.keys()):
                    if before.get(dep) != after.get(dep):
                        sign = '+' if dep not in before else '-' if dep not in after else '~'
                        snap['deps_changed'].append((path, sign, dep))
            except (KeyError, ValueError, UnicodeError, OSError, Problem):
                issues.append('No dependency comparison for ' + path)
        head = self.head()
        commits = self.commits_since(base, head)
        branch = self.cmd('symbolic-ref', '--short', '-q', 'HEAD', optional=True)
        snap.update(branch=os.fsdecode(branch).strip() if branch else (head or 'unborn')[:8],
                    base=base, initial=self.mark.get('initial', False), since=self.mark['time'], commits=commits, touched=sorted(touched),
                    added=sum(r[1] for r in rows.values()), removed=sum(r[2] for r in rows.values()),
                    new=sum(r[0]=='A' for r in rows.values()), modified=sum(r[0]=='M' for r in rows.values()),
                    deleted=sum(r[0]=='D' for r in rows.values()))
