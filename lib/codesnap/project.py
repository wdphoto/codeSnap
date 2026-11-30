"""Current project size, independent of HEAD, the index contents and review marks."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re
import stat

from .packages import nearest_package
from .scope import MAX_FILE, Problem, checked_path, file_stamp, regular


READ_BUDGET = 32 * 1024 * 1024
FOLDER_DEPTH = 3  # a shallow overview, not a listing of every directory or file
# These are file types, not parsers: source LOC includes comments and blanks.
SOURCE = {ext: lang for lang, extensions in {
    'Python': 'py pyi pyw', 'JavaScript': 'js jsx cjs mjs', 'TypeScript': 'ts tsx cts mts',
    'Lua': 'lua', 'Shell': 'sh bash zsh fish', 'PowerShell': 'ps1 psm1', 'Ruby': 'rb rake',
    'Go': 'go', 'Rust': 'rs', 'C': 'c', 'C/C++ headers': 'h', 'C++': 'cc cpp cxx hpp hh hxx',
    'Objective-C': 'm mm', 'C#': 'cs', 'Swift': 'swift', 'Java': 'java', 'Kotlin': 'kt kts',
    'PHP': 'php', 'Perl': 'pl pm', 'R': 'r', 'Julia': 'jl', 'Dart': 'dart', 'Scala': 'scala',
    'Elixir': 'ex exs', 'Erlang': 'erl hrl', 'Haskell': 'hs lhs', 'Zig': 'zig', 'SQL': 'sql',
    'HTML': 'html htm', 'CSS': 'css', 'Sass': 'scss sass', 'Vue': 'vue', 'Svelte': 'svelte',
}.items() for ext in extensions.split()}
TEXT = {ext: lang for lang, extensions in {
    'Markdown': 'md mdx markdown', 'Text': 'txt text rst', 'JSON': 'json jsonc jsonl ipynb',
    'YAML': 'yaml yml', 'TOML': 'toml', 'XML': 'xml plist', 'SVG': 'svg',
    'Config': 'ini cfg conf properties', 'Tabular data': 'csv tsv',
}.items() for ext in extensions.split()}
SCRIPTS = {'python': 'Python', 'node': 'JavaScript', 'deno': 'TypeScript', 'ruby': 'Ruby',
           'perl': 'Perl', 'lua': 'Lua', **dict.fromkeys(('sh', 'bash', 'zsh', 'fish'), 'Shell')}


def file_type(path, data):
    name = path.name.lower()
    ext = path.suffix.lower()[1:]
    if ext in SOURCE:
        return SOURCE[ext], True
    if name in ('makefile', 'gnumakefile', 'dockerfile'):
        return ('Dockerfile' if name == 'dockerfile' else 'Makefile'), True
    if data.startswith(b'#!'):
        line = data[:256].partition(b'\n')[0].decode('ascii', 'ignore')
        for token in line[2:].split():
            command = re.sub(r'[\d.]+$', '', token.rsplit('/', 1)[-1])
            if command in SCRIPTS:
                return SCRIPTS[command], True
        return 'Other script', True
    if name in ('.gitignore', '.gitattributes', '.editorconfig', '.npmrc'):
        return 'Config', False
    return TEXT.get(ext, 'Other text'), False


def measure(path, data):
    # Exclude NUL-bearing files and binary control bytes in the prefix. No text decoding needed.
    if b'\0' in data or re.search(rb'[\x01-\x08\x0e-\x1f\x7f]', data[:8192]):
        return None
    # CRLF is one line ending; an unterminated last line still counts.
    loc = data.count(b'\n')
    if b'\r' in data:
        loc += data.count(b'\r') - data.count(b'\r\n')
    loc += int(bool(data) and not data.endswith((b'\n', b'\r')))
    language, source = file_type(path, data)
    return language, loc, source


@dataclass
class Size:
    lines: int = 0
    source: int = 0
    files: int = 0

    def add(self, lines, source):
        self.lines += lines
        self.source += lines if source else 0
        self.files += 1


def size_groups():
    return defaultdict(Size)


@dataclass
class Overview:
    total: Size = field(default_factory=Size)
    languages: dict = field(default_factory=size_groups)
    folders: dict = field(default_factory=size_groups)  # top-level partition, including root files
    packages: dict = field(default_factory=size_groups)
    excluded: Counter = field(default_factory=Counter)
    issues: list = field(default_factory=list)
    subfolders: dict = field(default_factory=lambda: defaultdict(size_groups))  # parent path -> children

    def count_folder(self, path, lines, source):
        parts = path.parts[:-1]
        if not parts:
            self.folders['(root files)'].add(lines, source)
            return
        parent = ''
        for part in parts[:FOLDER_DEPTH]:
            groups = self.subfolders[parent] if parent else self.folders
            name = part + '/'
            groups[name].add(lines, source)
            parent += name


class ProjectScanner:
    def __init__(self):
        self.cache = {}  # in memory, per open card; metadata and counts, never file contents

    def scan(self, root, inventory, package_roots):
        view = Overview(issues=list(inventory.issues))
        remaining = READ_BUDGET
        skipped = Counter()
        cache = {}
        for name in sorted(inventory.names):
            try:
                path = checked_path(root, name)
                st = path.lstat()
                if not stat.S_ISREG(st.st_mode):
                    view.excluded['link, special file or submodule'] += 1
                    continue
                if st.st_size > MAX_FILE:
                    skipped['over the per-file limit'] += 1
                    continue
                signature = file_stamp(st)
                old = self.cache.get(name)
                if old is not None and signature == old[0]:
                    result = old[1]
                else:
                    if st.st_size > remaining:
                        skipped['over the scan read budget'] += 1
                        continue
                    data = regular(root, name, min(MAX_FILE, remaining))
                    if data is None:  # indexed but deleted from the working directory
                        continue
                    remaining -= len(data)
                    result = measure(path, data)
                cache[name] = (signature, result)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, Problem, RuntimeError):
                skipped['unreadable or changed while scanning'] += 1
                continue
            if result is None:
                view.excluded['binary'] += 1
                continue
            language, loc, source = result
            rel = Path(name)
            view.total.add(loc, source)
            view.languages[language].add(loc, source)
            view.count_folder(rel, loc, source)
            if package_roots:
                owner = nearest_package(rel, package_roots) or '(outside packages)'
                view.packages[owner].add(loc, source)
        view.issues.extend(f'{n} file(s) {why}' for why, n in sorted(skipped.items()))
        # Replace, don't extend: a warm card must forget files removed since its last scan.
        self.cache = cache
        return view
