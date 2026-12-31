"""Safety checks against disposable Git repositories, never real worktrees."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import worktree_gate as gate


class RealGitSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='gate-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.owner = self.root / 'owner'
        self.owner.mkdir()
        (self.owner / 'running.jsonl').write_text('')
        self.source = self.root / 'source'
        self.remote = self.root / 'remote.git'
        self.tree = self.root / 'linked'
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', GIT_TERMINAL_PROMPT='0')
        self.git('init', '--bare', str(self.remote), cwd=self.root)
        self.git('init', str(self.source), cwd=self.root)
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'core.hooksPath', '/dev/null')
        (self.source / '.gitignore').write_text('*.ignored\n')
        (self.source / 'tracked').write_text('saved\n')
        (self.source / 'nested').mkdir()
        (self.source / 'nested/file').write_text('saved\n')
        self.git('add', '.')
        self.git('commit', '-m', 'initial')
        self.git('remote', 'add', 'origin', str(self.remote))
        self.git('push', 'origin', 'HEAD:refs/heads/main')
        self.git('worktree', 'add', '-b', 'test-linked', str(self.tree))
        self.assertTrue(gate.git_is_safe(self.tree), 'fixture must be a clean, pushed linked worktree')

    def git(self, *args, cwd=None):
        return subprocess.run(['/usr/bin/git', *args], cwd=cwd or self.source, env=self.env,
                              check=True, capture_output=True, text=True)

    def test_dirty_tree_is_kept(self):
        (self.tree / 'tracked').write_text('unsaved\n')
        self.assertFalse(gate.git_is_safe(self.tree))

    def test_ignored_file_is_kept(self):
        (self.tree / 'secret.ignored').write_text('not disposable')
        self.assertFalse(gate.git_is_safe(self.tree))

    def test_unpushed_commit_is_kept(self):
        (self.tree / 'tracked').write_text('new commit\n')
        self.git('add', 'tracked', cwd=self.tree)
        self.git('commit', '-m', 'local only', cwd=self.tree)
        self.assertFalse(gate.git_is_safe(self.tree))

    def test_main_checkout_is_kept(self):
        self.assertFalse(gate.git_is_safe(self.source))

    def test_nested_directory_is_kept(self):
        self.assertFalse(gate.git_is_safe(self.tree / 'nested'))

    def test_no_remote_is_kept(self):
        self.git('remote', 'remove', 'origin')
        self.assertFalse(gate.git_is_safe(self.tree))

    def test_failed_ls_remote_is_kept(self):
        self.git('remote', 'set-url', 'origin', str(self.root / 'missing.git'))
        self.assertFalse(gate.git_is_safe(self.tree))

    def test_open_file_is_in_use(self):
        child = subprocess.Popen(['python3', '-u', '-c',
                                  'import sys; f=open(sys.argv[1]); print("ready", flush=True); sys.stdin.read()',
                                  str(self.tree / 'tracked')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            self.assertFalse(gate.not_in_use(self.tree, self.owner))
        finally:
            child.stdin.close()
            child.wait(timeout=10)
            child.stdout.close()

    def test_locked_worktree_is_kept(self):
        self.git('worktree', 'lock', str(self.tree))
        self.assertFalse(gate.git_is_safe(self.tree))
        self.git('worktree', 'unlock', str(self.tree))
        self.assertTrue(gate.git_is_safe(self.tree))

    def test_locked_worktree_does_not_stop_later_candidate(self):
        second = self.root / 'second'
        self.git('worktree', 'add', '-b', 'second', str(second))
        self.git('worktree', 'lock', str(self.tree))
        manifest = self.root / 'manifest.md'
        manifest.write_text(f'Disposable: {self.tree}\nDisposable: {second}\n')
        with patch.object(gate, 'candidates', return_value=[(manifest, self.tree), (manifest, second)]), \
             patch.object(gate, 'not_protected', return_value=True), \
             patch.object(gate, 'not_in_use', return_value=True), \
             patch.object(gate, 'remove_worktree') as remove, contextlib.redirect_stderr(io.StringIO()):
            gate.cleanup(self.owner)
        remove.assert_called_once_with(second)


if __name__ == '__main__':
    unittest.main()
