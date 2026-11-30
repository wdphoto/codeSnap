"""Read direct npm declarations and locate package owners; never run a package manager."""
import hashlib
import json

from .scope import MAX_FILE, Problem, checked_path, file_stamp, regular


MAX_MANIFESTS = 128
MANIFEST_BUDGET = 4 * 1024 * 1024
DEPENDENCY_KINDS = {'dependencies': 'runtime', 'devDependencies': 'dev',
                    'peerDependencies': 'peer', 'optionalDependencies': 'optional'}


def declarations(data):
    try:
        obj = json.loads(data)
    except RecursionError as e:
        raise ValueError('manifest nesting too deep') from e
    if not isinstance(obj, dict):
        raise ValueError('expected a JSON object')
    deps = {}
    for field, kind in DEPENDENCY_KINDS.items():
        items = obj.get(field, {})
        if not isinstance(items, dict) or not all(isinstance(v, str) for v in items.values()):
            raise ValueError('invalid ' + field)
        deps.update({kind + ':' + k: v for k, v in items.items()})
    return deps


def dep_hashes(deps):
    # Specifiers can be private URLs. Persist only the names/kinds and spec fingerprints.
    return {k: hashlib.sha256(v.encode('utf-8', 'surrogatepass')).hexdigest() for k, v in deps.items()}


def is_manifest(name):
    return name == 'package.json' or name.endswith('/package.json')


def nearest_package(path, roots):
    """Parents are innermost first. A root manifest owns paths under '.'."""
    return next((str(parent) for parent in path.parents if parent in roots), None)


class ManifestScanner:
    """Reuse parsed declarations for unchanged manifests, never their file contents."""
    def __init__(self):
        self.cache = {}

    def scan(self, root, inventory):
        names = sorted(n for n in inventory.names if is_manifest(n))
        result, issues, cache = {}, [], {}
        remaining = MANIFEST_BUDGET
        limited = 0
        for path in names[:MAX_MANIFESTS]:
            try:
                st = checked_path(root, path).lstat()
                key = (path, file_stamp(st))
                if key in self.cache:
                    result[path] = self.cache[key]
                else:
                    if remaining < st.st_size <= MAX_FILE:
                        limited += 1
                        continue
                    data = regular(root, path, min(MAX_FILE, remaining))
                    if data is None:
                        continue
                    remaining -= len(data)
                    result[path] = declarations(data)
                cache[key] = result[path]
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError, RuntimeError, Problem):
                issues.append('Cannot read ' + path)
        self.cache = cache
        if len(names) > MAX_MANIFESTS:
            issues.append(f'Package list limited to {MAX_MANIFESTS} manifests')
        if limited:
            issues.append(f'Package read budget reached ({limited} skipped)')
        if inventory.issues:
            issues.append('Package list based on a partial inventory')
        return result, issues
