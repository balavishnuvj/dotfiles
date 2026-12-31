# Worktree admission

`lane.sh create` measures the destination host before `git worktree add`. It includes `~/workspace/anyteam-one/worktrees`, `~/workspace/chakor/worktrees`, `~/workspace/chakor-wt` and `~/lanes` when present. It uses allocated KiB from `du -sk`, converted to decimal bytes. At 75 GB it warns; at 100 GB it refuses. A measurement failure refuses creation. No cleanup or exception is automatic.

The destination-host lock covers the measurement and Git creation for callers using this guard, including callers on different machines. It does not cover direct `git worktree add`, other creation tools, installs, or later growth. A checkout or install can grow past 100 GB after admission. Use the existing cleanup and owner-exception process; do not treat this admission check as a filesystem quota or a complete growth limit. Worktrees outside the listed roots are not measured. No scheduler is added or changed.
