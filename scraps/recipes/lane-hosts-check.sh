#!/usr/bin/env bash
# Exercise host selection without opening any SSH connection.
set -euo pipefail

lane=${1:-"$(cd "$(dirname "$0")" && pwd)/lane.sh"}
state=$(dirname "$lane")
feature=__lane_hosts_self_check_no_state__
if [ -e "$state/$feature" ]; then
  echo "FAIL: self-check state path already exists: $state/$feature" >&2
  exit 1
fi

ssh() {
  if [ "${LANE_CHECK_SSH_MODE:-}" = probe ]; then
    printf '8 0 16 16 0\n'
  else
    echo 'FAIL: SSH was called' >&2
    return 97
  fi
}
export -f ssh
export LANE_STATE_DIR="$state"
export LANE_CHECK_SSH_MODE=probe
hosts=$(bash "$lane" hosts)
first=$(printf '%s\n' "$hosts" | sed -n '1s/[[:space:]].*//p')
second=$(printf '%s\n' "$hosts" | sed -n '2s/[[:space:]].*//p')
count=$(printf '%s\n' "$hosts" | wc -l | tr -d ' ')
if [ "$first" != devbox-anil-mac-mini ] || [ "$second" != asus ] || [ "$count" != 2 ]; then
  printf 'FAIL: unexpected default hosts:\n%s\n' "$hosts" >&2
  exit 1
fi
echo 'PASS: default host order is devbox-anil-mac-mini, asus'

export LANE_CHECK_SSH_MODE=refuse
if output=$(bash "$lane" create "$feature" chakor self-check --host spark 2>&1); then
  echo 'FAIL: create --host spark succeeded' >&2
  exit 1
fi
case "$output" in
  *'FAIL: SSH was called'*) echo 'FAIL: create called SSH' >&2; exit 1 ;;
esac
case "$output" in
  *'DGX Spark is banned'*) ;;
  *) printf 'FAIL: refusal was not reported: %s\n' "$output" >&2; exit 1 ;;
esac
echo 'PASS: create --host spark is refused before SSH'

# Saved state can outlive a change to the allowed host list. Exercise every
# command that connects using HOST, with SSH still stubbed above.
trap 'rm -f "$state/$feature"' EXIT
for command in sync run bg logs changed shell destroy; do
  printf 'HOST=spark\nREPO=deskie\nBRANCH=self-check\n' > "$state/$feature"
  if output=$(bash "$lane" "$command" "$feature" 2>&1); then
    echo "FAIL: $command with saved spark host succeeded" >&2
    exit 1
  fi
  case "$output" in
    *'FAIL: SSH was called'*) echo "FAIL: $command called SSH" >&2; exit 1 ;;
  esac
  case "$output" in
    *'DGX Spark is banned'*) ;;
    *) printf 'FAIL: %s did not report refusal: %s\n' "$command" "$output" >&2; exit 1 ;;
  esac
  echo "PASS: $command refuses saved spark host before SSH"
done
