"""Bounded, read-only file access shared by the current inventory and Git deltas."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import select
import stat
import subprocess
import time


class Problem(Exception):
    pass


OMIT = {'.git', '.tank', 'node_modules', 'vendor', 'dist', 'build', 'target', '__pycache__', '.venv'}
LOCKS = {'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'Cargo.lock'}
GIT_EXCLUDES = [':(exclude,glob)**/' + p + '/**' for p in sorted(OMIT)] + [
    ':(exclude,glob)**/' + p for p in sorted(LOCKS)]
MAX_FILE = 2 * 1024 * 1024
MAX_PATHS = 20_000
GIT_METADATA_BYTES = 8 * 1024 * 1024
GIT_LISTING_SECONDS = 5
GIT_READ_CHUNK = 64 * 1024


def allowed(name):
    path = Path(name)
    parts = path.parts
    return (bool(parts) and not path.is_absolute() and '..' not in parts
            and OMIT.isdisjoint(parts) and parts[-1] not in LOCKS)


def checked_path(root, name):
    path = root / name
    if not allowed(name):
        raise Problem('outside file scope')
    try:
        if path.parent.resolve() != path.parent:
            raise Problem('outside file scope')
    except RuntimeError as e:
        raise Problem('symlink loop') from e
    return path


def file_stamp(st):
    """Cache counts, not bytes: detect replacement, growth and same-size edits."""
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def regular(root, name, limit=MAX_FILE):
    """Read only small regular files on this worktree (never devices, pipes or links)."""
    path = checked_path(root, name)
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(mode):
        raise Problem('not a regular file')
    # The leaf may change after lstat: don't follow a new link or block on a FIFO.
    # Check the opened descriptor's type/size, and cap the read even if the file grows.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_size > limit:
            raise Problem('oversize or non-regular file')
        data = f.read(limit + 1)
    if len(data) > limit:
        raise Problem('oversize file')
    return data


def git_argv(root, *args, config=()):
    return ['git', '--no-pager', '--no-optional-locks', '-c', 'core.fsmonitor=false',
            *config, '-C', str(root), *args]


@dataclass
class Inventory:
    names: set = field(default_factory=set)
    issues: list = field(default_factory=list)


def require_path_slot(known, name):
    if len(known) >= MAX_PATHS and name not in known:
        raise Problem(f'Git listing limit reached ({MAX_PATHS:,} paths)')


class GitListing:
    """Share a byte allowance, a wall-clock deadline and distinct paths across Git -z commands."""
    def __init__(self, root, config=()):
        self.root, self.config = root, config
        self.remaining = GIT_METADATA_BYTES
        self.deadline = time.monotonic() + GIT_LISTING_SECONDS
        self.names = set()

    def path(self, raw):
        name = os.fsdecode(raw)
        if name.endswith('/') or not allowed(name):
            return None
        require_path_slot(self.names, name)
        self.names.add(name)
        return name

    def _time_left(self):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Problem('Git listing timed out')
        return left

    @contextmanager
    def records(self, *args):
        """Consume to EOF to check Git's exit status. Early exits still kill and reap it."""
        self._time_left()
        argv = git_argv(self.root, *args, config=self.config)
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            fields = self._fields(proc, args[0])
            try:
                yield fields
            finally:
                fields.close()
                if proc.poll() is None:
                    proc.kill()  # Popen's context manager waits on exit, including parser failures

    def _fields(self, proc, command):
        fd = proc.stdout.fileno()
        tail = bytearray()
        while True:
            if not select.select([fd], [], [], self._time_left())[0]:
                raise Problem('Git listing timed out')
            # At the exact limit, a one-byte probe distinguishes clean EOF from overflow.
            chunk = os.read(fd, min(GIT_READ_CHUNK, self.remaining or 1))
            if not chunk:
                break
            if not self.remaining:
                raise Problem('Git listing limit reached (metadata bytes)')
            self.remaining -= len(chunk)

            # Only NUL ends a record. Carry a split field without repeatedly copying it.
            parts = chunk.split(b'\0')
            if len(parts) == 1:
                tail.extend(chunk)
                continue
            if tail:
                tail.extend(parts[0])
                parts[0] = bytes(tail)
            tail = bytearray(parts.pop())
            yield from parts

        try:
            status = proc.wait(timeout=self._time_left())
        except subprocess.TimeoutExpired as e:
            raise Problem('Git listing timed out') from e
        if status:
            raise Problem(f'Git {command} listing failed (exit {status})')
        if tail:
            raise Problem('Incomplete Git listing (missing final NUL)')


def git_inventory(root):
    """LOC can use a labeled partial inventory. Change totals need a complete listing."""
    listing = GitListing(root)
    result = Inventory(names=listing.names)
    try:
        with listing.records('ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', *GIT_EXCLUDES) as records:
            for raw in records:
                listing.path(raw)
    except (OSError, Problem) as e:
        result.issues.append(str(e))
    return result


def folder_inventory(root):
    """No Git needed. Budget directory entries too, not just readable files."""
    result = Inventory()
    pending = [root]
    visited = failed = 0
    while pending:
        directory = pending.pop()
        try:
            if directory != root and (directory.resolve() != directory or os.path.lexists(directory/'.git')):
                continue  # a link or a nested checkout is a boundary
            with os.scandir(directory) as entries:
                for entry in entries:
                    visited += 1
                    if visited > MAX_PATHS:
                        result.issues.append(f'folder walk limited to {MAX_PATHS:,} entries')
                        return result
                    if entry.name in OMIT or entry.name in LOCKS:
                        continue
                    path = Path(entry.path)
                    if entry.is_dir(follow_symlinks=False):
                        if not entry.name.startswith('.'):
                            pending.append(path)
                    else:
                        result.names.add(str(path.relative_to(root)))
        except (OSError, RuntimeError):  # includes a directory disappearing or becoming a link loop
            failed += 1
    if failed:
        result.issues.append(f'{failed} folders could not be read')
    return result
