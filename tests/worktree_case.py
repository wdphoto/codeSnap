"""Real files and Git, but never the developer's checkout, config, or review marks."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))


class WorktreeCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'test worktree'
        self.root.mkdir()
        self.state = self.root.parent / 'state'
        # A runner launched from a Git hook may point GIT_DIR or the index at a real repo.
        isolated = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        isolated.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                        GIT_CEILING_DIRECTORIES=str(self.root.parent), XDG_STATE_HOME=str(self.state))
        env = patch.dict(os.environ, isolated, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.root), '-c', 'user.name=Fixture',
                               '-c', 'user.email=test@local.invalid', *args],
                              check=True, capture_output=True).stdout

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'fixture')
