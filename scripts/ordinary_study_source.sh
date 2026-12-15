#!/bin/bash
# Private, offline Git replay. Run from the verified NICO release root.
# No history traversal, remote, checkout hooks, application imports or mounting.
set -euo pipefail
umask 077
commit=${1:?full original commit required}
tree=${2:?full tree required}
out=${3:?new absolute path outside the checkout required}
[[ $commit =~ ^[a-f0-9]{40}$ && $tree =~ ^[a-f0-9]{40}$ && -d .git ]]
[[ $out == /* && $(realpath -m -- "$out") != "$(pwd -P)"/* ]]

local_git() {
    env -i PATH=/usr/bin:/bin LC_ALL=C GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
        GIT_ALLOW_PROTOCOL='' GIT_TERMINAL_PROMPT=0 /usr/bin/git --no-replace-objects \
        --no-lazy-fetch --no-optional-locks -c core.hooksPath=/dev/null -c core.fsmonitor=false "$@"
}

[[ $(local_git rev-parse HEAD) == "$commit" && $(local_git rev-parse 'HEAD^{tree}') == "$tree" ]]
[[ -z $(local_git status --porcelain --untracked-files=all) ]]
mkdir -- "$out"
reviewer="$out/source/reviewer"
snapshot="$out/source/snapshot.git"
# One original commit and precisely its tree closure. Do not synthesize
# an orphan commit or copy any of the original repository configuration.
{
    printf '%s\n' "$commit" "$tree"
    local_git ls-tree -rt --format='%(objectname)' "$tree"
} | LC_ALL=C sort -u | local_git pack-objects --stdout --threads=1 --window=0 \
    --no-reuse-object --no-reuse-delta --compression=6 > "$out/snapshot.pack"

for store in "$reviewer/.git" "$snapshot"; do
    mkdir -p "$store/refs" "$store/objects/pack"
    printf '%s\n' "$commit" > "$store/HEAD"
    printf '%s\n' "$commit" > "$store/shallow"
    local_git --git-dir="$store" index-pack --no-rev-index --stdin < "$out/snapshot.pack" > /dev/null
    local_git --git-dir="$store" fsck --strict --no-reflogs --no-dangling
    cmp "$out/snapshot.pack" "$store"/objects/pack/*.pack
done
local_git -C "$reviewer" read-tree "$tree"
local_git -C "$reviewer" checkout-index --all
# Check Git objects, clean checkout, installed bytes and reviewed source pins.
# This source-only CLI uses the standard library and Git. No NICO runtime.
python3 -I -S -B "$(dirname -- "$0")/ordinary_offline_source_preflight.py" \
    "$reviewer" "$snapshot" "$commit" "$tree" --installed "$(pwd -P)" > "$out/source-proof.json"
(
    cd "$out"
    sha256sum snapshot.pack source-proof.json > SHA256SUMS
    sha256sum -c SHA256SUMS
    cat source-proof.json
)
