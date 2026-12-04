#!/usr/bin/env bash
# Source-only candidate for the EXISTING reviewed NICO owned-proof VM.
# Protected orchestration is responsible for authenticating the run, checkout,
# runner, archive pins and prepared bytes before this body is reachable.
set -euo pipefail
# Fixed diagnostic exits only. No command, path, environment or raw output.
phase=40
trap 'status=$?; if (( status != 0 )); then
  if (( phase == 41 && ((status >= 42 && status <= 47) || (status >= 50 && status <= 55) || (status >= 60 && status <= 66) || status == 49 || (status >= 68 && status <= 101)) )); then exit "$status"; fi
  exit "$phase"
fi' EXIT
mode=${6:-typegen}
if [[ "$mode" == comparison ]]; then
  exec 3>&-
  [[ "${GITHUB_RUN_ID:-}" =~ ^[1-9][0-9]{0,19}$ && "${GITHUB_WORKFLOW_SHA:-}" == "${GITHUB_SHA:-}" ]]
fi
if [[ $# -lt 5 || $# -gt 6 || ( "$mode" != typegen && "$mode" != census && "$mode" != comparison ) || "$(id -u)" == 0 ]]; then
  echo 'Owned type generation prerequisites missing' >&2
  exit 1
fi
: "${RUNNER_TEMP:?}"
: "${GITHUB_WORKSPACE:?}"
[[ "${GITHUB_REPOSITORY:-}" == BoneManTGRM/NICO ]]
[[ "${GITHUB_EVENT_NAME:-}" == workflow_dispatch ]]
[[ "${GITHUB_REF:-}" == refs/heads/fix/ordinary-direct-return-privacy ]]
[[ "${GITHUB_RUN_ATTEMPT:-}" == 1 ]]
stage=$(realpath -e -- "$1")
runtime=$(realpath -e -- "$2")
cache=$(realpath -e -- "$3")
reviewed=$(realpath -e -- "$4")
gitroot=$(realpath -e -- "$GITHUB_WORKSPACE")
temp=$(realpath -e -- "$RUNNER_TEMP")
# The reviewed hosted isolation overlays /tmp and /run. Build inputs and
# results must remain in the runner's dedicated work volume.
[[ "$temp" == /home/runner/work/_temp && "$gitroot" == /home/runner/work/NICO/NICO ]]
commands="$temp/_runner_file_commands"
[[ "$(realpath -e -- "$commands")" == "$commands" ]]
[[ "$(dirname "${GITHUB_ENV:?}")" == "$commands" ]]
[[ "$stage" == "$temp/"* && "$runtime" == "$temp/"* && "$cache" == "$temp/"* ]]
[[ "$reviewed" == "$gitroot/tools/owned-typecheck-install/commissioned" ]]
if [[ "$mode" == comparison ]]; then
  [[ "$stage" == "$temp/nico-typegen-stage" && "$runtime" == "$temp/nico-typegen-runtime" ]]
fi
[[ "${stage%/*}" == "$temp" && "${runtime%/*}" == "$temp" && "${cache%/*}" == "$temp" ]]
[[ "$stage" != "$runtime" && "$stage" != "$cache" && "$cache" != "$runtime" ]]
[[ "${GITHUB_SHA:-}" =~ ^[a-f0-9]{40}$ && "${GITHUB_WORKFLOW_SHA:-}" =~ ^[a-f0-9]{40}$ ]]
[[ "$(git --no-replace-objects -C "$gitroot" rev-parse HEAD)" == "$GITHUB_SHA" ]]
[[ "$(sha256sum "$reviewed/materialize_deps.py" | cut -d' ' -f1)" == 4ea0052ce72ce1aa151ea38cb229b9a91835e26bec903ef75a3e0f3899ec114d ]]
[[ "$(sha256sum "$reviewed/generate_types.py" | cut -d' ' -f1)" == 50ce8c750406dd0c33a7b6e6c7292dde114366a88a288800cf2f69e5194795d2 ]]
[[ "$5" == 95d70649d89920d2076cc59d027ebe602d8b68b8e781915015a120350c85389f ]]
[[ "$(sha256sum "$stage/source-inventory.json" | cut -d' ' -f1)" == "$5" ]]
[[ -d "$stage/web" && ! -L "$stage/web" && -d "$runtime" && ! -L "$runtime" ]]
[[ -d "$cache" && ! -L "$cache" && ! -e "$stage/web/node_modules" && ! -L "$stage/web/node_modules" ]]
[[ ! -e "$stage/web/.next" && ! -L "$stage/web/.next" ]]
uid=$(id -u)
gid=$(id -g)
# The checked-out scripts are never run as root. root performs only the
# namespace/mount setup for this ephemeral hosted VM. The PID namespace
# ensures a timed-out producer cannot leave background tools running.
phase=41
sudo -n -- /usr/bin/unshare --mount --net --ipc --pid --fork --kill-child --mount-proc --propagation private \
  /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C /usr/bin/bash -ceu '
    phase=42
    trap "status=\$?; if (( status != 0 )); then
      if (( (phase == 45 && status >= 50 && status <= 55) || (phase == 47 && status >= 60 && status <= 66) || (phase == 49 && status >= 68 && status <= 101) )); then exit \$status; fi
      exit \$phase
    fi" EXIT
    # Mirror the already exercised NICO owned runner boundary.
    ip link set lo up
    test "$(ip -o link show | wc -l)" -eq 1
    routes4=$(ip route show default)
    routes6=$(ip -6 route show default)
    test -z "$routes4$routes6"
    mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k tmpfs /run
    mount -t tmpfs -o nosuid,nodev,mode=1777 tmpfs /tmp
    mount -t tmpfs -o ro,nosuid,nodev,noexec,size=64k tmpfs "$8"
    stage=$1
    runtime=$2
    cache=$3
    reviewed=$4
    uid=$5
    gid=$6
    source_inventory_sha=$7
    phase=43
    mount --bind "$runtime" "$runtime"
    mount -o remount,bind,ro,nosuid,nodev "$runtime"
    phase=44
    mount -t sysfs -o ro,nosuid,nodev,noexec sysfs /sys
    drop=(/usr/bin/setpriv --reuid "$uid" --regid "$gid" --clear-groups
          --no-new-privs --bounding-set=-all --inh-caps=-all --ambient-caps=-all)
    cd /
    if [[ "$9" == census ]]; then
      # Root handles only fixed-name bytes in namespace-private /run.
      # Read the checkout as the runner, then seal the exact verified copy.
      mount -t tmpfs -o nosuid,nodev,noexec,size=64k,mode=0755 tmpfs /run
      "${drop[@]}" /usr/bin/head -c 16385 "$reviewed/verify_installed_census.py" > /run/nico-census.py
      echo "a173c07333d4c5705d9903ea714f97ef74a0b15394968147648a323b498b76db  /run/nico-census.py" | sha256sum --check --status
      chmod 0444 /run/nico-census.py
      mount -o remount,ro,nosuid,nodev,noexec /run
    fi
    phase=45
    "${drop[@]}" /usr/bin/python3 -I "$reviewed/materialize_deps.py" \
       "$stage" "$runtime/node" "$runtime/npm/bin/npm-cli.js" "$cache" \
       8e5f6f3429f8cdbe693cdc29904e9d5a7b127a494bd15c804bd54c7403bfcbe7 \
       a191c38b19905ee1031e134cebe8201f0d6b4e98f119bc908ea16c963ddc878c
    phase=46
    modules="$stage/web/node_modules"
    [[ -d "$modules" && ! -L "$modules" ]]
    mount --bind "$modules" "$modules"
    mount -o remount,bind,ro,nosuid,nodev "$modules"
    phase=47
    if [[ "$9" == census ]]; then
      "${drop[@]}" /usr/bin/python3 -I /run/nico-census.py "$modules"
      exit 0
    fi
    if [[ "$9" == comparison ]]; then
      # Finish generation in its own PID namespace before sealing the stage.
      /usr/bin/unshare --pid --fork --kill-child --mount-proc -- "${drop[@]}" \
        /usr/bin/python3 -I "$reviewed/generate_types.py" "$stage" "$runtime/node" "$source_inventory_sha"
      phase=49
      test "$(realpath -e -- "$stage")" = "$stage"
      mount --bind "$stage" "$stage"
      mount -o remount,bind,ro,nosuid,nodev,noexec "$stage"
      mount -t tmpfs -o nosuid,nodev,noexec,size=16m,mode=0755 tmpfs /run
      seal() {
        "${drop[@]}" /usr/bin/head -c "$4" "$1" > "/run/$2"
        echo "$3  /run/$2" | sha256sum --check --status
        chmod 0444 "/run/$2"
      }
      seal "$reviewed/verify_installed_census.py" nico-census.py a173c07333d4c5705d9903ea714f97ef74a0b15394968147648a323b498b76db 16385
      seal "$reviewed/compare_prepared_resolver.cjs" compare_prepared_resolver.cjs 8637bcf7a25c75cd796d527126412462c12c3a8e43ff94f29920a9c651b315dd 16385
      seal "${12}/scripts/nico_typecheck_private_parity_worker_v1.cjs" nico_typecheck_private_parity_worker_v1.cjs 29614d918f5298d214b9f7e53d1adff2026be320271d07de61a5cb49114dfd41 32769
      seal "${12}/scripts/nico_typecheck_closure_parity_v1.cjs" nico_typecheck_closure_parity_v1.cjs 7178c9b6f0433af5114ba50399c7214e5b27f8e7bb6f469c8bcf218a69ac9c2c 32769
      seal "${12}/scripts/nico_typecheck_private_trace_host_v1.cjs" nico_typecheck_private_trace_host_v1.cjs 1f511822dd0f036a78e71f851c218e4fc68c4ecb6ce38eeec2f0f3d048e1d440 32769
      seal "${12}/scripts/nico_typecheck_resolver_parity_v1.cjs" nico_typecheck_resolver_parity_v1.cjs 29337f5c43aadecbfdba4e046bad9be63b35ddb5bddc6fc940b934d593195695 32769
      mkdir -p /run/typescript/lib
      seal "$modules/typescript/lib/typescript.js" typescript/lib/typescript.js 569177652966bd528c319171c7dd22860dbf72bde116cbc4f644f1d02bb12e39 9144217
      seal "$modules/typescript/package.json" typescript/package.json 9332e97c30d3e53ed54910b89207ed657fb444066484df6e5b6965bf130865e9 65537
      mount -o remount,ro,nosuid,nodev,noexec /run
      "${drop[@]}" /usr/bin/python3 -I /run/nico-census.py --compare-only "${10}" "${11}"
      exit 0
    fi
    "${drop[@]}" /usr/bin/python3 -I "$reviewed/generate_types.py" \
       "$stage" "$runtime/node" "$source_inventory_sha"
  ' -- "$stage" "$runtime" "$cache" "$reviewed" "$uid" "$gid" "$5" "$commands" "$mode" "$GITHUB_SHA" "${GITHUB_RUN_ID:-}" "$gitroot"
if [[ "$mode" == census || "$mode" == comparison ]]; then exit 0; fi
# Do not upload a candidate receipt or inputs from here. A separate trusted
# admission step must first validate the generated bytes and compiler closure.
# The assessment does not run inside this namespace; hosted loopback
# PostgreSQL remains outside. Only the exact draft output can cross this exit.
phase=48
python3 -I - "$stage" "$5" <<'PYTHON'
import hashlib, json, os, pathlib, stat, sys
stage = pathlib.Path(sys.argv[1])
names = {"cache-life.d.ts", "root-params.d.ts", "routes.d.ts", "validator.ts"}
def bounded(p, maximum):
    if p.resolve(strict=True) != p:
        raise ValueError("unexpected_generation_output_path")
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fd:
        meta = os.fstat(fd.fileno())
        if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= maximum:
            raise ValueError("unexpected_generation_output_size")
        raw = fd.read(maximum + 1)
        if len(raw) != meta.st_size:
            raise ValueError("unstable_generation_output")
        return raw
manifest = json.loads(bounded(stage/"typegen-draft-inventory.json", 4096))
if (manifest.get("schema") != "nico.typegen-draft-only.v1"
        or manifest.get("commit") != "faaa10b037eb58e4175561b96dadf0d929764df4"
        or manifest.get("tree") != "2b34a0dcd034e872c21142b4c742b63e80c08714"
        or manifest.get("source_stage_sha256") != sys.argv[2]
        or manifest.get("node_sha256") != "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
        or manifest.get("next_version") != "16.3.5"
        or not isinstance(manifest.get("generated"), dict) or set(manifest["generated"]) != names):
    raise SystemExit("Owned type generation draft did not qualify for readback")
types = stage/"web"/".next"/"types"
if types.resolve(strict=True) != types or {p.name for p in types.iterdir()} != names:
    raise SystemExit("Owned type generation results changed")
count = 0
for name in sorted(names):
    raw = bounded(types/name, 1024**2); count += len(raw)
    if hashlib.sha256(raw).hexdigest() != manifest["generated"][name] or count > 2*1024**2:
        raise SystemExit("Owned type generation result digest or size mismatch")
PYTHON
printf '%s\n' 'Owned type generation produced a draft inventory.'
