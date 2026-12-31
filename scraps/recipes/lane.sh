#!/usr/bin/env bash
# Per-feature worktree lanes on our own machines -- use BEFORE remote-dev-vm-wt.sh.
#
# !! AGENTS: COMMIT AND PUSH BEFORE `sync`. Lanes pull from GitHub; they cannot see
# !! uncommitted local work.
#
#   ./lane.sh hosts                              # load / free RAM / lanes per host
#   ./lane.sh create  <feat> <repo> <branch> [--host H]   # worktree + install; host auto-picked
#   ./lane.sh sync    <feat>                     # fetch + reset to origin/<branch> + install
#   ./lane.sh run     <feat> <cmd...>            # run in the lane, foreground
#   ./lane.sh bg      <feat> <cmd...>            # run in tmux; read with `logs`
#   ./lane.sh logs    <feat> [lines]             # tail of the last `bg` run (+ exit code)
#   ./lane.sh changed <feat> [base]              # deskie: test only packages in your diff
#   ./lane.sh shell   <feat>                     # interactive shell in the lane
#   ./lane.sh list                               # all lanes, all hosts
#   ./lane.sh destroy <feat>                     # remove worktree + branch + state
#
# repo: deskie | backie | chakor.   Hosts, in pick order: mini (devbox-anil-mac-mini),
# asus (WSL Ubuntu on devbox-asus; 12 cores, 15 GB -- WSL's share of the 31 GB box).
#
# RESOURCES -- no fixed CPU or memory caps, by design. Lanes take what is idle and
# yield the rest:
#   - every command runs under `nice -n 10`, so other people's work wins the CPU;
#   - on Linux it also runs with OOM score +500, so if the box runs out of memory the
#     kernel kills our lane, not someone else's process;
#   - $LANE_JOBS is set to the cores free *right now* (nproc minus 1-min load, min 2).
#     Use it instead of a fixed number:  pytest -n $LANE_JOBS,
#     turbo --concurrency=$LANE_JOBS.  `changed` already does.
# Never DGX Spark (decisions.md 2026-12-03).
#
# If every host is busy, `create` says so and exits 3: fall back to remote-dev-vm-wt.sh.
set -uo pipefail

STATE="${LANE_STATE_DIR:-$HOME/.cache/anyteam-lanes}"
mkdir -p "$STATE"
HOSTS=(devbox-anil-mac-mini asus)
# A host is "busy" once 1-min load reaches 80% of its cores or 80% of its memory is in
# use (by anyone).
BUSY_PCT=80

repo_dir() {  # host repo -> primary checkout path on that host
  if [ "$2" = chakor ]; then
    echo "\$HOME/workspace/anyteam-one/chakor-lane-source"
    return
  fi
  case "$1" in
    devbox-anil-mac-mini) echo "\$HOME/workspace/anyteam-one/anyteam-$2" ;;
    *) echo "\$HOME/workspace/anyteam-$2" ;;
  esac
}
lane_dir() { echo "\$HOME/lanes/$1"; }

# Every remote command runs in bash with the devbox env loaded (Node 24 first on
# PATH, NODE_AUTH_TOKEN, shared TURBO_CACHE_DIR), at low priority.
refuse_spark() {
  if [ "$1" = spark ]; then echo "ERROR: DGX Spark is banned (decisions.md 2026-12-03)" >&2; return 1; fi
}

rsh() {  # host script
  local h="$1"; shift
  refuse_spark "$h" || return 1
  local target="$h" remote="bash -s"
  [ "$h" = asus ] && { target=devbox-asus; remote="wsl -d Ubuntu -- bash -s"; }
  # tr: Windows' ssh can interleave NULs into WSL output.
  ssh -o ConnectTimeout=10 -o BatchMode=yes "$target" "$remote" <<EOF | tr -d '\000'

[ -f ~/.devbox_env ] && . ~/.devbox_env
cores=\$(getconf _NPROCESSORS_ONLN)
load=\$(uptime | sed -E 's/.*load averages?: *([0-9.]+).*/\1/' | cut -d. -f1)
export LANE_JOBS=\$(( cores - load )); [ \$LANE_JOBS -lt 2 ] && export LANE_JOBS=2
lowprio() { if command -v choom >/dev/null; then nice -n 10 choom -n 500 -- "\$@"; else nice -n 10 "\$@"; fi; }
$*
EOF
}

probe() {  # host -> "cores load freeGB totalGB lanes" or nothing if unreachable
  rsh "$1" '
    if [ "$(uname)" = Darwin ]; then
      ps=$(pagesize); free=$(vm_stat | awk -v ps=$ps "/Pages (free|inactive|speculative)/ {gsub(\"\\\\.\",\"\",\$NF); s+=\$NF} END {print int(s*ps/1073741824)}")
      total=$(( $(sysctl -n hw.memsize) / 1073741824 ))
    else free=$(awk "/MemAvailable/ {print int(\$2/1048576)}" /proc/meminfo); total=$(awk "/MemTotal/ {print int(\$2/1048576)}" /proc/meminfo); fi
    echo "$cores $load $free $total $(ls -1 ~/lanes 2>/dev/null | wc -l | tr -d " ")"' 2>/dev/null
}

pick_host() {
  local h c l f t n
  for h in "${HOSTS[@]}"; do
    read -r c l f t n < <(probe "$h") || continue
    [ -n "${c:-}" ] || continue
    if (( l * 100 < c * BUSY_PCT )) && (( (t - f) * 100 < t * BUSY_PCT )); then echo "$h"; return 0; fi
    echo "  $h busy (>= ${BUSY_PCT}%): load $l on $c cores, $((t - f))/${t} GB used" >&2
  done
  return 1
}

need_feat() {
  feat="${1:?feature name required}"
  [[ "$feat" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "ERROR: bad feature name: $feat" >&2; exit 2; }
}
load_state() {
  need_feat "$1"
  [ -f "$STATE/$feat" ] || { echo "ERROR: no lane '$feat' (see: $0 list)" >&2; exit 1; }
  # shellcheck disable=SC1090
  . "$STATE/$feat"   # HOST REPO BRANCH
  refuse_spark "$HOST" || exit 1
}

install_cmd() {
  case "$1" in
    chakor) echo ':' ;;
    deskie) echo 'pnpm install --frozen-lockfile --reporter=silent || { echo "ERROR: pnpm install failed; rerun it via lane.sh shell to see why"; exit 1; }; [ -d node_modules ] || { echo "ERROR: pnpm install left no node_modules"; exit 1; }' ;;
    backie) echo 'poetry env use 3.12 >/dev/null 2>&1; poetry install --no-interaction --quiet' ;;
  esac
}

cmd="${1:-}"; shift || true
case "$cmd" in
hosts)
  for h in "${HOSTS[@]}"; do
    if read -r c l f t n < <(probe "$h") && [ -n "${c:-}" ]; then
      printf '%-22s cpu %3s%% (%s/%s)  mem %3s%% (%s/%s GB)  lanes %s\n' "$h" $((l*100/c)) "$l" "$c" $(((t-f)*100/t)) $((t-f)) "$t" "$n"
    else printf '%-22s unreachable\n' "$h"; fi
  done ;;

create)
  need_feat "${1:-}"; repo="${2:?repo: deskie|backie|chakor}"; branch="${3:?branch required}"; shift 3
  case "$repo" in deskie|backie|chakor) ;; *) echo "ERROR: repo must be deskie, backie or chakor" >&2; exit 2 ;; esac
  host=""; [ "${1:-}" = "--host" ] && host="${2:?}"
  [ -f "$STATE/$feat" ] && { echo "ERROR: lane '$feat' exists; use sync" >&2; exit 1; }
  [ -n "$host" ] || host=$(pick_host) || { echo "ALL HOSTS BUSY -- use remote-dev-vm-wt.sh" >&2; exit 3; }
  R=$(repo_dir "$host" "$repo"); L=$(lane_dir "$feat")
  gate=$(base64 < "$(dirname "$0")/worktree_gate.py" | tr -d "\n") || exit 1
  rsh "$host" "
    set -e
    cd \"$R\"
    git fetch --quiet origin
    git worktree prune
    if git ls-remote --exit-code --heads origin '$branch' >/dev/null; then
      git fetch --quiet origin '$branch'
      python3 -c \"import base64;exec(base64.b64decode('$gate'))\" /usr/bin/git worktree add --quiet -B 'lane/$feat' \"$L\" \"origin/$branch\"
    elif [ '$repo' = chakor ]; then
      echo 'ERROR: push the Chakor branch and mirror it before creating a lane' >&2
      exit 1
    else
      echo '  branch $branch not on origin yet -- lane starts from origin/main'
      python3 -c \"import base64;exec(base64.b64decode('$gate'))\" /usr/bin/git worktree add --quiet -B 'lane/$feat' \"$L\" origin/main
    fi
    cd \"$L\"
    $(install_cmd "$repo")
    echo \"  $feat on \$(hostname -s): $repo $branch -> \$(git rev-parse --short HEAD)  ($L)\"
  " || { echo "ERROR: create failed on $host" >&2; exit 1; }
  printf 'HOST=%q\nREPO=%q\nBRANCH=%q\n' "$host" "$repo" "$branch" > "$STATE/$feat" ;;

sync)
  load_state "${1:-}"
  rsh "$HOST" "
    set -e; cd \"$(lane_dir "$feat")\"
    git fetch --quiet origin '$BRANCH'
    old=\$(git rev-parse HEAD)
    git reset --quiet --hard 'origin/$BRANCH'
    if ! git diff --quiet \"\$old\" HEAD -- pnpm-lock.yaml poetry.lock 2>/dev/null || [ \"$REPO\" = deskie -a ! -d node_modules ]; then
      $(install_cmd "$REPO")
    fi
    echo \"  $feat -> \$(git rev-parse --short HEAD) on \$(hostname -s)\"
  " ;;

run)
  load_state "${1:-}"; shift
  rsh "$HOST" "cd \"$(lane_dir "$feat")\" && lowprio bash -c $(printf '%q' "$*")" ;;

bg)
  load_state "${1:-}"; shift
  # The job goes into a script file so tmux never has to re-parse the command.
  rsh "$HOST" "
    S=~/lanes/.$feat.sh; LOG=~/lanes/.$feat.log
    {
      echo '[ -f ~/.devbox_env ] && . ~/.devbox_env'
      echo \"export LANE_JOBS=\$LANE_JOBS\"
      declare -f lowprio
      echo 'cd $(lane_dir "$feat")'
      echo 'lowprio bash -c $(printf '%q' "$*")'
    } > \"\$S\"
    tmux kill-session -t 'lane-$feat' 2>/dev/null || true
    tmux new -d -s 'lane-$feat' \"bash \$S > \$LOG 2>&1; echo EXIT \\\$? >> \$LOG\"
    echo '  started in tmux lane-$feat on '\$(hostname -s)'; read with: lane.sh logs $feat'
  " ;;

logs)
  load_state "${1:-}"
  rsh "$HOST" "
    LOG=~/lanes/.$feat.log
    [ -f \$LOG ] || { echo '  no bg run yet'; exit 0; }
    tail -n ${2:-40} \$LOG
    grep -q '^EXIT' \$LOG || echo '  (still running)'" ;;

changed)
  load_state "${1:-}"; base="${2:-origin/main}"
  [ "$REPO" = deskie ] || { echo "ERROR: changed is deskie-only" >&2; exit 2; }
  rsh "$HOST" "
    set -e; cd \"$(lane_dir "$feat")\"
    git fetch --quiet origin 2>/dev/null || true
    B=\$(git merge-base '$base' HEAD) || { echo 'ERROR: no merge-base with $base'; exit 1; }
    PKGS=\$(git diff --name-only \"\$B\"...HEAD | while read -r f; do
        d=\$(dirname \"\$f\")
        while [ \"\$d\" != . ] && [ \"\$d\" != / ]; do
          [ -f \"\$d/package.json\" ] && { node -p \"require('./\$d/package.json').name || ''\"; break; }
          d=\$(dirname \"\$d\")
        done
      done | sort -u | grep -v '^\$' || true)
    [ -n \"\$PKGS\" ] || { echo '  no workspace package changed (root/config change, or no diff)'; exit 0; }
    ARGS=\$(echo \"\$PKGS\" | sed 's/^/--filter=/' | tr '\n' ' ')
    echo \"  running on \$(hostname -s) with LANE_JOBS=\$LANE_JOBS: turbo run test \$ARGS\"
    lowprio pnpm exec turbo run test \$ARGS --concurrency=\$LANE_JOBS
  " ;;

shell)
  load_state "${1:-}"
  if [ "$HOST" = asus ]; then ssh -t devbox-asus "wsl -d Ubuntu --cd ~/lanes/$feat"
  else ssh -t "$HOST" "cd $(lane_dir "$feat") && exec \$SHELL -l"; fi ;;

list)
  for f in "$STATE"/*; do [ -f "$f" ] || continue; ( . "$f"; printf '%-30s %-22s %-7s %s\n' "$(basename "$f")" "$HOST" "$REPO" "$BRANCH" ); done ;;

destroy)
  load_state "${1:-}"
  rsh "$HOST" "
    tmux kill-session -t 'lane-$feat' 2>/dev/null || true
    cd \"$(repo_dir "$HOST" "$REPO")\" && git worktree remove --force \"$(lane_dir "$feat")\" 2>/dev/null; git worktree prune
    git branch -D 'lane/$feat' >/dev/null 2>&1 || true
    rm -f ~/lanes/.$feat.log ~/lanes/.$feat.sh
    echo '  removed lane $feat'
  "
  rm -f "$STATE/$feat" ;;

*) sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
