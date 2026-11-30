#!/usr/bin/env bash
# GitHub calls its normal shell for other events. On the owned push, only
# the unprivileged inner shell may execute the selected test step.
set -euo pipefail
case "${NICO_OWNED_QUALIFICATION:?}" in
  false) exec /bin/bash --noprofile --norc -eo pipefail "$1" ;;
  true) ;;
  *) exit 1 ;;
esac
exec >/dev/null 2>&1
test -f "$1"
runner_uid=$(id -u)
runner_gid=$(id -g)
test "$runner_uid" != 0
commands_dir="${RUNNER_TEMP:?}/_runner_file_commands"
test -d "$commands_dir"
test "$(dirname "${GITHUB_ENV:?}")" = "$commands_dir"

# The inner process receives no Actions file-command paths, provider
# credentials or proxies. setup-python's shared libraries stay available.
test_env=("PATH=$PATH" "HOME=$HOME" "LD_LIBRARY_PATH=${LD_LIBRARY_PATH:-}"
          "LANG=C.UTF-8" "CI=true" "GITHUB_ACTIONS=true"
          "NICO_OWNED_QUALIFICATION=true" "PYTHONHASHSEED=0"
          "PYTHONFAULTHANDLER=1" "PYTHONUNBUFFERED=1")
if [[ -v NICO_TEST_SHARD ]]; then
  test "${NICO_TEST_SHARDS:?}" = 12
  test_env+=("NICO_TEST_SHARD=$NICO_TEST_SHARD" "NICO_TEST_SHARDS=$NICO_TEST_SHARDS")
fi

exec sudo -n -- /usr/bin/unshare --net --mount --ipc --pid --fork --mount-proc \
  --propagation private /bin/bash -eu -o pipefail -c '
    ip link set lo up
    interfaces=$(ip -o link show | wc -l)
    test "$interfaces" -eq 1
    routes4=$(ip route show default)
    routes6=$(ip -6 route show default)
    test -z "$routes4$routes6"
    mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k tmpfs /run
    mount -t tmpfs -o nosuid,nodev,mode=1777 tmpfs /tmp
    mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k tmpfs "$3"
    uid=$1 gid=$2 script=$4
    shift 4
    exec setpriv --reuid="$uid" --regid="$gid" --clear-groups --no-new-privs \
      --inh-caps=-all --ambient-caps=-all --bounding-set=-all \
      /usr/bin/env -i "$@" /bin/bash --noprofile --norc -eo pipefail "$script"
  ' -- "$runner_uid" "$runner_gid" "$commands_dir" "$1" "${test_env[@]}"
