"""Prove each real-Git safety test detects a broken check in a scratch copy."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CASES = [
    ('dirty tree', 'test_dirty_tree_is_kept', 'if status.returncode or status.stdout:', 'if status.returncode:'),
    ('ignored file', 'test_ignored_file_is_kept', "'--untracked-files=all', '--ignored'", "'--untracked-files=all'"),
    ('unpushed commit', 'test_unpushed_commit_is_kept', "git('merge-base', '--is-ancestor', 'HEAD', sha).returncode == 0", 'True'),
    ('main checkout', 'test_main_checkout_is_kept', "if (path / common.stdout.strip()).resolve() == Path(actual.stdout.strip()).resolve():", 'if False:'),
    ('top level', 'test_nested_directory_is_kept', 'if top.returncode or Path(top.stdout.strip()).resolve() != path:', 'if top.returncode:'),
    ('no remote', 'test_no_remote_is_kept', 'if refs.returncode or not refs.stdout.strip():\n        return False', 'if refs.returncode or not refs.stdout.strip():\n        return True'),
    ('ls-remote failure', 'test_failed_ls_remote_is_kept', 'if refs.returncode or not refs.stdout.strip():\n        return False', 'if refs.returncode or not refs.stdout.strip():\n        return True'),
    ('open file', 'test_open_file_is_in_use', 'return check.returncode == 1 and not check.stdout and not check.stderr', 'return True'),
    ('locked worktree', 'test_locked_worktree_is_kept', "if len(matching) != 1 or any(field == 'locked' or field.startswith('locked ') for field in matching[0]):", 'if len(matching) != 1:'),
]
source = (HERE / 'worktree_gate.py').read_text()
with tempfile.TemporaryDirectory(prefix='gate-mutations-') as tmp:
    scratch = Path(tmp)
    shutil.copy(HERE / 'test_real_git_safety.py', scratch)
    for name, test, old, new in CASES:
        if source.count(old) != 1:
            sys.exit(f'{name}: mutation no longer matches exactly once')
        (scratch / 'worktree_gate.py').write_text(source.replace(old, new))
        # Avoid stale bytecode when two mutants have the same size and timestamp.
        result = subprocess.run([sys.executable, '-B', '-m', 'unittest', f'test_real_git_safety.RealGitSafetyTests.{test}'],
                                cwd=scratch, capture_output=True, text=True)
        if result.returncode == 0 or 'FAIL: ' + test not in result.stderr:
            sys.exit(f'{name}: expected assertion failure, got:\n{result.stdout}{result.stderr}')
        print(f'{name}: RED (expected assertion failure)')
print('All mutations detected; run the real suite separately for GREEN.')
