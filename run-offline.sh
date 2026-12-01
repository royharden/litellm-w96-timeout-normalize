#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 3 ]; then
    echo "Usage: bash run-offline.sh UPSTREAM_CHECKOUT PYTHON DEPENDENCY_SITE_PACKAGES" >&2
    exit 2
fi

study=$(cd -- "$(dirname -- "$0")" && pwd -P)
upstream=$(realpath -- "$1")
python=$(realpath -- "$2")
dependencies=$(realpath -- "$3")
if [ ! -d "$dependencies" ] || [ ! -x "$python" ]; then
    echo "An existing Python interpreter and offline dependency directory are required." >&2
    exit 2
fi

pin=5d5e3685c1d52841082c199a88f8190f35e7be9b
export GIT_OPTIONAL_LOCKS=0
check_git() {
    git -c "safe.directory=$upstream" -c core.autocrlf=true \
        -c core.checkStat=minimal -c core.trustctime=false -C "$upstream" "$@"
}
if [ "$(check_git rev-parse HEAD)" != "$pin" ] ||
   [ "$(check_git remote get-url origin)" != https://github.com/BerriAI/litellm.git ] ||
   check_git symbolic-ref -q HEAD >/dev/null; then
    echo "Expected a detached BerriAI/litellm checkout at $pin." >&2
    exit 2
fi
source_status=$(check_git status --porcelain --untracked-files=normal -- litellm pyproject.toml)
if [ -n "$source_status" ]; then
    echo "The pinned package source or package metadata differs from the checkout." >&2
    exit 2
fi

parent_net=$(readlink /proc/self/ns/net)
scratch=$(mktemp -d)
trap 'rmdir -- "$scratch/cache" "$scratch" 2>/dev/null || true' EXIT
mkdir -- "$scratch/cache"

cd -- "$study"
env -i PATH=/usr/bin:/bin HOME="$scratch" TMPDIR="$scratch" XDG_CACHE_HOME="$scratch/cache" \
    LANG=C.UTF-8 PYTHONPATH="$upstream:$dependencies" PYTHONDONTWRITEBYTECODE=1 \
    PYTHONNOUSERSITE=1 OSI_UPSTREAM_ROOT="$upstream" \
    unshare --user --map-root-user --net -- /bin/bash -eu -c '
        if [ "$(readlink /proc/self/ns/net)" = "$1" ] ||
           [ "$(awk -F: "NR > 2 { gsub(/ /,\"\",\$1); print \$1 }" /proc/net/dev)" != lo ]; then
            echo "Expected an isolated network namespace with loopback only." >&2
            exit 2
        fi
        shift
        exec "$1" -B -s -m unittest -v test_timeout_lab
    ' bash "$parent_net" "$python"
