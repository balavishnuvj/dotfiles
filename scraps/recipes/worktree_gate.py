#!/usr/bin/env python3
"""Serialize and check cooperating worktree admissions on the destination host."""
import contextlib
import fcntl
import os
from pathlib import Path
import subprocess
import sys

WARN = 75_000_000_000
LIMIT = 100_000_000_000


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


@contextlib.contextmanager
def creation_lock():
    path = Path.home() / '.cache/worktree-admission.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def admit(command):
    try:
        with creation_lock():
            size = measure()
            if size >= WARN:
                print(f'WARNING: worktree roots use {size / 1e9:.2f} GB ({size // 1024} KiB); target 50 GB, limit 100 GB. Reuse or clean safely.', file=sys.stderr)
            if size >= LIMIT:
                print('ERROR: admission refused at 100 GB; a specific owner exception is required.', file=sys.stderr)
                return 1
            return subprocess.call(command)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'ERROR: worktree admission could not measure or lock: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit('usage: worktree_gate.py COMMAND [ARG ...]')
    sys.exit(admit(sys.argv[1:]))
