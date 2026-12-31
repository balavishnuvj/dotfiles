#!/usr/bin/env python3
"""Serialize and check cooperating worktree admissions on the destination host."""
import contextlib
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import subprocess
import sys

WARN = 75_000_000_000
LIMIT = 100_000_000_000
MIN_FREE = 10_000_000_000


def measure():
    home = Path.home()
    roots = [home / 'workspace/anyteam-one/worktrees',
             home / 'workspace/chakor/worktrees', home / 'workspace/chakor-wt',
             home / 'lanes']
    total = 0
    found = False
    for root in roots:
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


def admit(command):
    try:
        with creation_lock() as fd:
            size = measure()
            if size >= WARN:
                print(f'WARNING: worktree roots use {size / 1e9:.2f} GB ({size // 1024} KiB); target 50 GB, limit 100 GB. Reuse or clean safely.', file=sys.stderr)
            if size >= LIMIT:
                print('ERROR: admission refused at 100 GB; a specific owner exception is required.', file=sys.stderr)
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
            log_warning(f'WARNING: worktree roots use {size / 1e9:.2f} GB ({size // 1024} KiB); limit 100 GB. This checkout was not blocked.')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log_warning(f'WARNING: worktree usage could not be measured: {exc}')
    return 0


def post_checkout(args):
    if len(args) == 3 and args[0] and set(args[0]) == {'0'} and args[2] == '1':
        return warn_checkout()
    return 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit('usage: worktree_gate.py COMMAND [ARG ...]')
    sys.exit(admit(sys.argv[1:]))
