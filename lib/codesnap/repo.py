"""Read a worktree and compare it with a private, per-worktree review mark."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile


class Problem(Exception):
    pass


OMIT = {'.git', '.tank', 'node_modules', 'vendor', 'dist', 'build', 'target', '__pycache__', '.venv'}
LOCKS = {'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'Cargo.lock'}
GIT_EXCLUDES = [':(exclude,glob)**/' + p + '/**' for p in sorted(OMIT)] + [
    ':(exclude,glob)**/' + p for p in sorted(LOCKS)]
MAX_FILE = 2 * 1024 * 1024
SECTIONS = {'dependencies': 'runtime', 'devDependencies': 'dev',
            'peerDependencies': 'peer', 'optionalDependencies': 'optional'}


def allowed(name):
    parts = Path(name).parts
    return bool(parts) and not Path(name).is_absolute() and '..' not in parts and not OMIT.intersection(parts) and parts[-1] not in LOCKS


def regular(root, name):
    """Read only small regular files on this worktree (never devices, pipes or links)."""
    path = root / name
    if not allowed(name) or path.parent.resolve() != path.parent:
        raise Problem('outside file scope')
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(mode):
        raise Problem('not a regular file')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_size > MAX_FILE:
            raise Problem('oversize or non-regular file')
        data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise Problem('oversize file')
    return data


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


def lines(data):
    if data is None or not data:
        return []
    chunks = data.split(b'\n')
    # Include the terminator in the comparison (a missing final newline is a change).
    return [s + b'\n' for s in chunks[:-1]] + ([chunks[-1]] if chunks[-1] else [])


def fingerprint(data):
    if data is None:
        return None
    if b'\0' not in data[:8192] and data.count(b'\n') > 40000:
        raise Problem('too many lines for dirty checkpoint')
    rows = None if b'\0' in data[:8192] else [hashlib.blake2b(s, digest_size=12).hexdigest() for s in lines(data)]
    return {'sha': hashlib.sha256(data).hexdigest(), 'lines': rows}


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
        p = subprocess.run(['git', '--no-pager', '--no-optional-locks', '-c', 'core.fsmonitor=false',
                            *config, '-C', str(root), *args], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem('Git unavailable or timed out') from e
    if p.returncode and not optional:
        raise Problem(os.fsdecode(p.stderr).strip()[:220] or 'Git read failed')
    return None if p.returncode else p.stdout


def paths(raw):
    return [os.fsdecode(p) for p in raw.split(b'\0') if p]


def unpack_diff(raw):
    """Git -z emits all raw records, then all numstat records. Names are not lines."""
    entries = iter(raw.split(b'\0'))
    out = {}
    for rec in entries:
        if not rec:
            continue
        if rec.startswith(b':'):
            old, new, _, _, status = rec[1:].split()
            name = os.fsdecode(next(entries))
            if allowed(name) and b'160000' not in (old, new):
                kind = status.decode()
                out[name] = ('M' if kind not in ('A', 'D') else kind, 0, 0)
        else:
            a, b, name = rec.split(b'\t', 2)
            name = os.fsdecode(name)
            if name in out:
                out[name] = (out[name][0], int(a) if a.isdigit() else 0, int(b) if b.isdigit() else 0)
    return out


class Worktree:
    def __init__(self, source, state=None):
        self.root = Path(source).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise Problem('source is not a directory')
        raw = run_git(self.root, 'rev-parse', '--show-toplevel', optional=True)
        self.git = bool(raw)
        self.manifest_cache = {}
        self.mark = None
        if not self.git:
            return
        self.root = Path(os.fsdecode(raw.removesuffix(b'\n'))).resolve()
        state = Path(state or os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state').resolve()/'codesnap'
        if state.is_relative_to(self.root):
            raise Problem('checkpoint directory must be outside the inspected worktree')
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()
        self.mark_path = state/(key + '.json')
        # Git can otherwise invoke configured clean filters even during a diff.
        keys = run_git(self.root, 'config', '-z', '--name-only', '--get-regexp', r'^filter\..*\.(clean|process|required)$', optional=True) or b''
        self.config = [v for k in paths(keys) for v in ('-c', k + ('=false' if k.endswith('.required') else '='))]
        try:
            self.mark = json.loads(self.mark_path.read_bytes())
            if not isinstance(self.mark, dict) or self.mark.get('version') != 1 or not isinstance(self.mark.get('files'), dict):
                raise ValueError('unsupported checkpoint')
            base = self.mark['head']
            if base is not None and not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', base):
                raise ValueError('invalid base commit')
        except FileNotFoundError:
            self.save(self.head(), {}, initial=True)
        except (ValueError, KeyError, TypeError) as e:
            raise Problem('unreadable checkpoint: ' + str(self.mark_path)) from e

    def cmd(self, *args, optional=False):
        return run_git(self.root, *args, config=self.config, optional=optional)

    def head(self):
        raw = self.cmd('rev-parse', '--verify', '--quiet', 'HEAD', optional=True)
        return raw.strip().decode() if raw else None

    def save(self, head, files, initial=False):
        import time
        mark = {'version': 1, 'head': head, 'initial': initial, 'time': time.time(), 'files': files}
        data = json.dumps(mark, separators=(',', ':')).encode()
        if len(data) > 4_000_000:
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
        raw = self.cmd('diff', '--raw', '--numstat', '-z', '--no-renames', '--no-ext-diff', '--no-textconv', '--ignore-submodules=all', base, '--', *GIT_EXCLUDES)
        rows = unpack_diff(raw)
        skipped = 0
        others = paths(self.cmd('ls-files', '-z', '--others', '--exclude-standard', '--', *GIT_EXCLUDES))
        budget = 16 * 1024 * 1024
        for name in others:
            if not allowed(name) or name.endswith('/'):
                continue
            try:
                if budget <= 0:
                    raise Problem('read budget reached')
                data = regular(self.root, name)
                if data is None:
                    continue
                budget -= len(data)
                if name in rows:  # removed from index, still on disk at the same path
                    delta = compare(fingerprint(self.blob(head, name)), fingerprint(data))
                    if delta:
                        rows[name] = delta
                    else:
                        del rows[name]
                else:
                    count = 0 if b'\0' in data[:8192] else data.count(b'\n') + int(bool(data) and not data.endswith(b'\n'))
                    rows[name] = ('A', count, 0)
            except (OSError, Problem):
                rows.setdefault(name, ('A', 0, 0))
                skipped += 1
        return rows, skipped

    def review(self):
        if not self.git:
            raise Problem('not a Git worktree')
        head = self.head()
        rows, skips = self.changes(head)
        if skips or len(rows) > 500:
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

    def packages(self):
        if self.git:
            names = paths(self.cmd('ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', ':(glob)**/package.json', *GIT_EXCLUDES))
        else:
            names = ['package.json']  # no unbounded walk from an arbitrary folder
        names = sorted({n for n in names if allowed(n)})
        result, issues, cache = {}, [], {}
        for path in names[:128]:
            try:
                st = (self.root/path).lstat()
                key = (path, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                if key in self.manifest_cache:
                    result[path] = self.manifest_cache[key]
                else:
                    data = regular(self.root, path)
                    if data is None:
                        continue
                    result[path] = declarations(data)
                cache[key] = result[path]
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError, UnicodeError, Problem):
                issues.append('Cannot read ' + path)
        self.manifest_cache = cache
        if len(names) > 128:
            issues.append('Package list limited to 128 manifests')
        return result, issues

    def snapshot(self):
        packages, issues = self.packages()
        snap = {'repo': self.root.name, 'root': str(self.root), 'git': self.git,
                'packages': packages, 'issues': issues, 'touched': [], 'deps_changed': []}
        if not self.git:
            return snap
        base = self.mark['head']
        rows, skipped = self.changes(base)
        marked = self.mark['files']
        for path, before in marked.items():
            if not allowed(path):
                raise Problem('invalid path in checkpoint')
            try:
                after = fingerprint(regular(self.root, path))
                delta = compare(before, after)
                if delta:
                    rows[path] = delta
                else:
                    rows.pop(path, None)
            except (OSError, Problem):
                skipped += 1
                rows.pop(path, None)
        if skipped:
            issues.append('Partial totals: %d unreadable/oversize paths' % skipped)
        boundaries = {str(Path(p).parent) for p in (*packages, *rows) if Path(p).name == 'package.json'}
        touched = set()
        for path in rows:
            owner = next((str(p) for p in Path(path).parents if str(p) in boundaries), None)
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
        reachable = not base or bool(head and self.cmd('merge-base', '--is-ancestor', base, head, optional=True) is not None)
        commits = int(self.cmd('rev-list', '--count', base+'..'+head if base else head)) if head and reachable else 0 if not head and not base else None
        branch = self.cmd('symbolic-ref', '--short', '-q', 'HEAD', optional=True)
        snap.update(branch=os.fsdecode(branch).strip() if branch else (head or 'unborn')[:8],
                    base=base, initial=self.mark.get('initial', False), since=self.mark['time'], commits=commits, touched=sorted(touched),
                    added=sum(r[1] for r in rows.values()), removed=sum(r[2] for r in rows.values()),
                    new=sum(r[0]=='A' for r in rows.values()), modified=sum(r[0]=='M' for r in rows.values()),
                    deleted=sum(r[0]=='D' for r in rows.values()))
        return snap
