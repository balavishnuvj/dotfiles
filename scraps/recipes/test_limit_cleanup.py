"""Exercise the cleanup using fake manifests and fake Git commands only."""
import contextlib
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import worktree_gate as gate

class CleanupTests(unittest.TestCase):
    def test_only_exact_manifest_line_marks_a_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.md'
            candidate = Path(tmp) / 'tree'
            manifest.write_text(f'- Disposable: {candidate}\nDisposable: {candidate} extra\n')
            self.assertFalse(gate.manifest_allows(manifest, candidate))
            manifest.write_text(f'Disposable: {candidate}\n')
            self.assertTrue(gate.manifest_allows(manifest, candidate))

    def test_every_safety_check_must_pass(self):
        checks = ('manifest_allows', 'not_protected', 'not_in_use', 'git_is_safe')
        for failed in checks:
            with self.subTest(failed=failed), contextlib.ExitStack() as stack:
                for check in checks:
                    stack.enter_context(patch.object(gate, check, return_value=check != failed))
                self.assertFalse(gate.may_remove(Path('/fake/manifest.md'), Path('/fake/tree'), Path('/fake/owner')))

    def test_cleanup_never_removes_rejected_or_dry_run(self):
        with patch.object(gate, 'candidates', return_value=[(Path('/fake/manifest.md'), Path('/fake/tree'))]), patch.object(gate, 'may_remove', return_value=False), patch.object(gate, 'remove_worktree') as remove:
            gate.cleanup(Path('/fake/owner'), dry_run=False)
            remove.assert_not_called()
        with patch.object(gate, 'candidates', return_value=[(Path('/fake/manifest.md'), Path('/fake/tree'))]), patch.object(gate, 'may_remove', return_value=True), patch.object(gate.subprocess, 'run', return_value=type('Result', (), {'stdout': '42 fake'})()), patch.object(gate, 'remove_worktree') as remove:
            gate.cleanup(Path('/fake/owner'), dry_run=True)
            remove.assert_not_called()

    def test_active_session_keeps_fake_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = Path(tmp)
            tree = (owner / 'fake-tree').resolve()
            (owner / 'running.jsonl').write_text('{"status":"running","dir":"' + str(tree) + '"}\n')
            with patch.object(gate.subprocess, 'run') as lsof:
                self.assertFalse(gate.not_in_use(tree, owner))
                lsof.assert_not_called()

    def test_unreadable_session_registry_keeps_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                gate.not_in_use(Path(tmp) / 'tree', Path(tmp))

    def test_proof_folder_keeps_fake_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root / 'tree'
            (tree / 'evidence').mkdir(parents=True)
            owner = root / 'owner'
            owner.mkdir()
            self.assertFalse(gate.not_protected(tree, owner))

    def test_clean_state_and_remote_commit_are_both_required(self):
        from subprocess import CompletedProcess
        def result(*args, **kwargs):
            cmd = args[0]
            if 'status' in cmd:
                return CompletedProcess(cmd, 0, '?? unsaved\n', '')
            raise AssertionError('a dirty tree must stop immediately')
        with patch.object(gate.subprocess, 'run', side_effect=result):
            self.assertFalse(gate.git_is_safe(Path('/fake/tree')))

    def test_git_requires_head_on_remote(self):
        from subprocess import CompletedProcess
        tree = Path('/fake/tree')
        def fake_run(cmd, **kwargs):
            args = cmd[3:]
            if args[0] == 'status': output, code = '', 0
            elif args == ['rev-parse', '--show-toplevel']: output, code = str(tree), 0
            elif args == ['rev-parse', '--git-common-dir']: output, code = '/fake/source/.git', 0
            elif args == ['rev-parse', '--absolute-git-dir']: output, code = '/fake/source/.git/worktrees/tree', 0
            elif args == ['worktree', 'list', '--porcelain', '-z']: output, code = 'worktree /fake/tree\0HEAD abc\0\0', 0
            elif args[0] == 'ls-remote': output, code = 'a' * 40 + '\trefs/heads/main\n', 0
            elif args[0] == 'merge-base': output, code = '', 1
            else: raise AssertionError(args)
            return CompletedProcess(cmd, code, output, '')
        with patch.object(gate.subprocess, 'run', side_effect=fake_run):
            self.assertFalse(gate.git_is_safe(tree))

    def test_actual_manifest_scan_requires_exact_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            owner = root / 'owner'
            manifest = owner / 'lanes' / 'lane' / 'tasks' / 'task' / 'manifest.md'
            manifest.parent.mkdir(parents=True)
            candidate = root / 'workspace/chakor/worktrees/fake'
            candidate.mkdir(parents=True)
            manifest.write_text(f'Disposable: {candidate}\n')
            with patch.object(gate.Path, 'home', return_value=root):
                self.assertEqual(gate.candidates(owner), [(manifest, candidate)])
                self.assertTrue(gate.not_protected(candidate, owner))
            (manifest.parent / 'proof.md').write_text(f'Proof is in {candidate}/capture.png')
            self.assertFalse(gate.not_protected(candidate, owner))

    def test_two_creations_run_one_at_a_time(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(gate.Path, 'home', return_value=Path(tmp)), patch.object(gate, 'measure', return_value=0), patch.object(gate, 'free_bytes', return_value=gate.MIN_FREE):
            active = 0
            peak = 0
            mutex = threading.Lock()
            results = []
            def fake_create(*args, **kwargs):
                nonlocal active, peak
                with mutex:
                    active += 1
                    peak = max(peak, active)
                time.sleep(.1)
                with mutex:
                    active -= 1
                return 0
            with patch.object(gate.subprocess, 'call', side_effect=fake_create):
                workers = [threading.Thread(target=lambda: results.append(gate.admit(['fake-git']))) for _ in range(2)]
                for worker in workers: worker.start()
                for worker in workers: worker.join()
            self.assertEqual(results, [0, 0])
            self.assertEqual(peak, 1)

    def test_safe_fake_worktree_is_removed_only_after_recheck(self):
        fake = Path('/fake/tree')
        manifest = Path('/fake/manifest.md')
        with patch.object(gate, 'candidates', return_value=[(manifest, fake)]), patch.object(gate, 'may_remove', side_effect=[True, True]) as checks, patch.object(gate, 'remove_worktree') as remove, patch.object(gate.subprocess, 'run', return_value=type('Result', (), {'stdout': '42 fake'})()):
            gate.cleanup(Path('/fake/owner'))
            self.assertEqual(checks.call_count, 2)
            remove.assert_called_once_with(fake)

    def test_wrong_host_refuses_before_creation(self):
        with patch.object(gate, 'local_host', return_value='bala-mini'), patch.object(gate.subprocess, 'call') as call:
            self.assertNotEqual(gate.admit(['git', 'worktree', 'add', '/tmp/tree'], target_host='anil-mini'), 0)
            call.assert_not_called()

    def test_cleanup_runs_at_warning_then_remeasures(self):
        with patch.object(gate, 'measure', side_effect=[78_643_200 * 1024, 78_643_200 * 1024]), patch.object(gate, 'cleanup') as clean, patch.object(gate, 'free_bytes', return_value=gate.MIN_FREE), patch.object(gate.subprocess, 'call', return_value=0), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(gate.admit(['git']), 0)
            clean.assert_called_once()

    def test_hard_limit_after_cleanup_refuses(self):
        with patch.object(gate, 'measure', side_effect=[104_857_600 * 1024, 104_857_600 * 1024]), patch.object(gate, 'cleanup'), patch.object(gate.subprocess, 'call') as call, contextlib.redirect_stderr(io.StringIO()):
            self.assertNotEqual(gate.admit(['git']), 0)
            call.assert_not_called()

if __name__ == '__main__':
    unittest.main()
