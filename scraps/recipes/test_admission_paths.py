import unittest
from unittest.mock import patch
import worktree_gate as gate

class PathTests(unittest.TestCase):
    def test_direct_git_add_variants_are_gated(self):
        for args in (['worktree', 'add', 'x'], ['-C', '/repo', 'worktree', 'add', 'x'], ['-c', 'a=b', 'worktree', 'add', '--no-checkout', 'x']):
            with self.subTest(args=args): self.assertTrue(gate.is_worktree_add(args))
    def test_other_git_commands_are_not_gated(self):
        for args in (['status'], ['worktree', 'list'], ['commit', '-m', 'worktree add']):
            with self.subTest(args=args): self.assertFalse(gate.is_worktree_add(args))
    def test_zero_old_ref_invokes_post_checkout_guard(self):
        with patch.object(gate, 'warn_checkout', return_value=0) as guard:
            self.assertEqual(gate.post_checkout(['0'*40, '1'*40, '1']), 0)
            guard.assert_called_once()
    def test_normal_checkout_does_not_invoke_guard(self):
        with patch.object(gate, 'warn_checkout') as guard:
            self.assertEqual(gate.post_checkout(['1'*40, '2'*40, '1']), 0)
            guard.assert_not_called()
if __name__ == '__main__': unittest.main()

class SafeAdmissionTests(unittest.TestCase):
    def test_low_disk_refuses_before_git(self):
        with patch.object(gate, 'measure', return_value=0), patch.object(gate, 'free_bytes', return_value=9_999_999_999), patch.object(gate.subprocess, 'call') as call:
            self.assertNotEqual(gate.admit(['/usr/bin/git', 'worktree', 'add', 'x']), 0)
            call.assert_not_called()

    def test_measurement_error_refuses_before_git(self):
        with patch.object(gate, 'measure', return_value=0), patch.object(gate, 'free_bytes', side_effect=OSError('failed')), patch.object(gate.subprocess, 'call') as call:
            self.assertNotEqual(gate.admit(['/usr/bin/git', 'worktree', 'add', 'x']), 0)
            call.assert_not_called()

    def test_post_checkout_warning_never_calls_git_or_deletes(self):
        with patch.object(gate, 'measure', return_value=104_857_600 * 1024), patch.object(gate, 'log_warning') as log, patch.object(gate.subprocess, 'run') as run, patch.object(gate.subprocess, 'call') as call:
            self.assertEqual(gate.warn_checkout(), 0)
            log.assert_called_once()
            run.assert_not_called()
            call.assert_not_called()

    def test_post_checkout_measurement_failure_still_succeeds(self):
        with patch.object(gate, 'measure', side_effect=OSError('bad')), patch.object(gate, 'log_warning') as log:
            self.assertEqual(gate.warn_checkout(), 0)
            log.assert_called_once()

class WrapperTests(unittest.TestCase):
    def test_named_worktree_paths_call_admission_before_git(self):
        import runpy
        import sys
        from pathlib import Path
        wrapper = str(Path(gate.__file__).parent / 'git')
        for path in ('workspace/chakor/worktrees/task', 'workspace/chakor-wt/task', 'workspace/anyteam-one/worktrees/task'):
            with self.subTest(path=path), patch.object(sys, 'argv', [wrapper, 'worktree', 'add', path]), patch.object(gate, 'admit', return_value=1) as admit, patch.object(gate.os, 'execv') as direct:
                with self.assertRaises(SystemExit) as stopped:
                    runpy.run_path(wrapper, run_name='__main__')
                self.assertEqual(stopped.exception.code, 1)
                admit.assert_called_once_with(['/usr/bin/git', 'worktree', 'add', path])
                direct.assert_not_called()

    def test_other_git_commands_execute_without_admission(self):
        import runpy
        import sys
        from pathlib import Path
        wrapper = str(Path(gate.__file__).parent / 'git')
        with patch.object(sys, 'argv', [wrapper, 'status']), patch.object(gate, 'admit') as admit, patch.object(gate.os, 'execv') as direct:
            runpy.run_path(wrapper, run_name='__main__')
            admit.assert_not_called()
            direct.assert_called_once_with('/usr/bin/git', ['/usr/bin/git', 'status'])

class HookTests(unittest.TestCase):
    def test_over_limit_hook_warns_and_does_not_remove(self):
        import runpy
        import sys
        from pathlib import Path
        hook = str(Path(gate.__file__).parent / 'git-hooks' / 'post-checkout')
        with patch.object(sys, 'argv', [hook, '0'*40, '1'*40, '1']), patch.object(gate, 'measure', return_value=104_857_600 * 1024), patch.object(gate, 'log_warning') as log, patch.object(gate.subprocess, 'check_output', return_value='/nonexistent/repo/.git'), patch.object(gate.subprocess, 'run') as run, patch.object(gate.subprocess, 'call') as call:
            runpy.run_path(hook, run_name='__main__')
            log.assert_called_once()
            run.assert_not_called()
            call.assert_not_called()

    def test_existing_repository_hook_is_called_and_exit_preserved(self):
        import runpy
        import sys
        from pathlib import Path
        hook = str(Path(gate.__file__).parent / 'git-hooks' / 'post-checkout')
        with patch.object(sys, 'argv', [hook, '1'*40, '2'*40, '1']), patch.object(gate.subprocess, 'check_output', return_value='/repo/.git'), patch.object(Path, 'is_file', return_value=True), patch.object(gate.os, 'access', return_value=True), patch.object(gate.subprocess, 'call', return_value=23) as call:
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(hook, run_name='__main__')
            self.assertEqual(result.exception.code, 23)
            self.assertEqual(call.call_args.args[0][-3:], ['1'*40, '2'*40, '1'])
