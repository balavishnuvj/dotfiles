#!/usr/bin/env python3
"""Serialize and check cooperating worktree admissions on the destination host."""
import contextlib
from datetime import datetime, timezone
import fcntl
import os
import json
import socket
from pathlib import Path
import subprocess
import sys

TARGET = 50 * 1024**3
WARN = 75 * 1024**3
LIMIT = 100 * 1024**3
MIN_FREE = 10_000_000_000


def measure():
    home = Path.home()
    roots = [home / 'workspace/anyteam-one/worktrees',
             home / 'workspace/chakor/worktrees', home / 'workspace/chakor-wt']
    total = 0
    found = False
    for root in roots:
        if root.is_symlink():
            raise OSError(f'worktree root is a symlink: {root}')
        if not root.exists():
            continue
        found = True
        result = subprocess.run(['du', '-sk', str(root)], check=True,
                                capture_output=True, text=True)
        total += int(result.stdout.split()[0]) * 1024
    if not found:
        raise OSError('no configured worktree roots exist')
    return total


def free_bytes():
    stats = os.statvfs(Path.home())
    return stats.f_bavail * stats.f_frsize


@contextlib.contextmanager
def creation_lock():
    path = Path.home() / '.cache/worktree-admission.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield lock.fileno()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def local_host():
    return socket.gethostname().split('.')[0].lower()


def manifest_allows(manifest, path):
    return f'Disposable: {path}' in manifest.read_text().splitlines()


def overlaps(first, second):
    return first == second or first in second.parents or second in first.parents


def candidates(owner):
    lanes = owner / 'lanes'
    if not lanes.is_dir():
        raise OSError(f'missing task manifests at {lanes}')
    roots = [Path.home() / 'workspace/anyteam-one/worktrees',
             Path.home() / 'workspace/chakor/worktrees', Path.home() / 'workspace/chakor-wt']
    result = []
    for manifest in lanes.glob('*/tasks/*/manifest.md'):
        if manifest.is_symlink():
            continue
        for line in manifest.read_text().splitlines():
            if not line.startswith('Disposable: /'):
                continue
            path = Path(line[len('Disposable: '):])
            if str(path) != line[len('Disposable: '):] or not path.is_absolute():
                continue
            if any(root in path.parents for root in roots):
                result.append((manifest, path))
    return result


def not_protected(path, owner):
    # A symlink or an uncertain scan cannot prove that evidence stays safe.
    if not path.is_dir() or path.is_symlink() or path.resolve() != path:
        return False
    if overlaps(path, owner.resolve()):
        return False
    for root, dirs, files in os.walk(path, followlinks=False, onerror=lambda e: (_ for _ in ()).throw(e)):
        if any(name.lower() in {'tasks', 'proof', 'evidence', 'history'} for name in dirs + files):
            return False
    # A separate unmarked manifest mention is an explicit instruction to keep it.
    for manifest in (owner / 'lanes').glob('*/tasks/*/manifest.md'):
        for line in manifest.read_text().splitlines():
            if str(path) in line and line != f'Disposable: {path}':
                return False
    # Task notes may point at proof anywhere in the worktree. Treat any such
    # reference as protected rather than guessing whether it is expendable.
    for note in (owner / 'lanes').glob('*/tasks/**/*.md'):
        if note.name != 'manifest.md' and str(path) in note.read_text():
            return False
    return True


def not_in_use(path, owner):
    # The session registry and the OS must both be available and clear.
    running = owner / 'running.jsonl'
    with running.open() as sessions:
        for line in sessions:
            record = json.loads(line)
            if record.get('status') not in ('done', 'closed', 'failed', 'stopped', 'exited'):
                directory = record.get('dir')
                if not directory or not Path(directory).is_absolute():
                    return False
                if overlaps(path, Path(directory).resolve()):
                    return False
    check = subprocess.run(['lsof', '+D', str(path)], capture_output=True, text=True)
    return check.returncode == 1 and not check.stdout and not check.stderr


def git_is_safe(path):
    def git(*args):
        return subprocess.run(['/usr/bin/git', '-C', str(path), *args],
                              capture_output=True, text=True, timeout=30)
    status = git('status', '--porcelain=v1', '--untracked-files=all', '--ignored')
    if status.returncode or status.stdout:
        return False
    top = git('rev-parse', '--show-toplevel')
    if top.returncode or Path(top.stdout.strip()).resolve() != path:
        return False
    common = git('rev-parse', '--git-common-dir')
    actual = git('rev-parse', '--absolute-git-dir')
    if common.returncode or actual.returncode:
        return False
    if (path / common.stdout.strip()).resolve() == Path(actual.stdout.strip()).resolve():
        return False  # main checkout
    listing = git('worktree', 'list', '--porcelain', '-z')
    if listing.returncode:
        return False
    entries = [entry.split('\0') for entry in listing.stdout.split('\0\0') if entry]
    matching = [entry for entry in entries if entry[0] == f'worktree {top.stdout.strip()}']
    if len(matching) != 1 or any(field == 'locked' or field.startswith('locked ') for field in matching[0]):
        return False
    refs = git('ls-remote', '--heads', '--tags', 'origin')
    if refs.returncode or not refs.stdout.strip():
        return False
    for line in refs.stdout.splitlines():
        sha = line.split()[0]
        if len(sha) not in (40, 64) or any(c not in '0123456789abcdef' for c in sha):
            return False
        if git('merge-base', '--is-ancestor', 'HEAD', sha).returncode == 0:
            return True
    return False


def may_remove(manifest, path, owner):
    try:
        return (manifest_allows(manifest, path) and not_protected(path, owner)
                and not_in_use(path, owner) and git_is_safe(path))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'KEEP {path}: could not verify safety: {exc}', file=sys.stderr)
        return False


def remove_worktree(path):
    common = subprocess.run(['/usr/bin/git', '-C', str(path), 'rev-parse', '--git-common-dir'], check=True, capture_output=True, text=True).stdout.strip()
    common = (path / common).resolve()
    subprocess.run(['/usr/bin/git', '--git-dir', str(common), 'worktree', 'remove', str(path)], check=True)


def cleanup(owner=None, dry_run=False):
    owner = owner or Path.home() / 'chakor'
    try:
        for manifest, path in candidates(owner):
            if not may_remove(manifest, path, owner):
                print(f'KEEP {path}: safety checks did not all pass', file=sys.stderr)
                continue
            before = subprocess.run(['du', '-sk', str(path)], check=True, capture_output=True, text=True).stdout.split()[0]
            if dry_run:
                print(f'DRY RUN {path}: {before} KiB', file=sys.stderr)
                continue
            # Recheck immediately before each removal.
            if not may_remove(manifest, path, owner):
                print(f'KEEP {path}: safety changed', file=sys.stderr)
                continue
            parent_before = subprocess.run(['du', '-sk', str(path.parent)], check=True, capture_output=True, text=True).stdout.split()[0]
            remove_worktree(path)
            parent_after = subprocess.run(['du', '-sk', str(path.parent)], check=True, capture_output=True, text=True).stdout.split()[0]
            print(f'REMOVED {path}: worktree {before} KiB; parent {parent_before} KiB before, {parent_after} KiB after', file=sys.stderr)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'KEEP remaining worktrees: cleanup could not verify safety: {exc}', file=sys.stderr)


def admit(command, target_host=None):
    if target_host and target_host.lower().split('.')[0] != local_host():
        print(f'ERROR: worktree target host {target_host} is not this machine ({local_host()})', file=sys.stderr)
        return 1
    try:
        with creation_lock() as fd:
            size = measure()
            if size >= WARN:
                print(f'WARNING: worktree roots use {size / 1024**3:.2f} GiB; target {TARGET // 1024**3} GiB, limit 100 GiB. Running safe cleanup.', file=sys.stderr)
                cleanup()
                size = measure()
            if size >= LIMIT:
                print('ERROR: admission refused at 100 GiB; a specific owner exception is required.', file=sys.stderr)
                return 1
            free = free_bytes()
            if free < MIN_FREE:
                print(f'ERROR: admission refused: home volume has {free / 1e9:.2f} GB free; minimum 10 GB.', file=sys.stderr)
                return 1
            env = os.environ.copy()
            env['WORKTREE_ADMISSION_LOCK_FD'] = str(fd)
            return subprocess.call(command, env=env, pass_fds=(fd,))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'ERROR: worktree admission could not measure or lock: {exc}', file=sys.stderr)
        return 1


def is_worktree_add(args):
    args = list(args)
    while args and args[0].startswith('-'):
        option = args.pop(0)
        if option in ('-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env'):
            if not args:
                return False
            args.pop(0)
    return args[:2] == ['worktree', 'add']


def log_warning(message):
    print(message, file=sys.stderr)
    try:
        path = Path.home() / '.cache/worktree-admission.log'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as log:
            log.write(f'{datetime.now(timezone.utc).isoformat()} {os.getcwd()}: {message}\n')
    except OSError as exc:
        print(f'WARNING: could not write admission log: {exc}', file=sys.stderr)


def warn_checkout():
    try:
        size = measure()
        if size >= WARN:
            log_warning(f'WARNING: worktree roots use {size / 1024**3:.2f} GiB ({size // 1024} KiB); limit 100 GiB. This checkout was not blocked.')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log_warning(f'WARNING: worktree usage could not be measured: {exc}')
    return 0


def post_checkout(args):
    if len(args) == 3 and args[0] and set(args[0]) == {'0'} and args[2] == '1':
        return warn_checkout()
    return 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit('usage: worktree_gate.py [--host HOST] COMMAND [ARG ...] | --cleanup-dry-run')
    args = sys.argv[1:]
    if args == ['--cleanup-dry-run']:
        try:
            with creation_lock():
                cleanup(dry_run=True)
        except (OSError, ValueError) as exc:
            sys.exit(f'ERROR: cleanup dry run failed: {exc}')
        sys.exit(0)
    target = None
    if len(args) >= 2 and args[0] == '--host':
        target, args = args[1], args[2:]
    if not args:
        sys.exit('ERROR: creation command required')
    sys.exit(admit(args, target_host=target))
