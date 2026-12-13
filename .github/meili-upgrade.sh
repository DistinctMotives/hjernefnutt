#!/usr/bin/env bash
# If the Dockerfile's MEILI_VERSION differs from the base branch's, check that the new one opens the old one's index.
# Usage: .github/meili-upgrade.sh <base branch's Dockerfile>
set -euo pipefail
base=$1
if [[ $(grep '^ARG MEILI_VERSION=' "$base") == $(grep '^ARG MEILI_VERSION=' Dockerfile) ]]; then
  echo "MEILI_VERSION unchanged"
  exit 0
fi
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
.github/meili-bin.sh "$base" "$dir/old"
.github/meili-bin.sh Dockerfile "$dir/new"
MEILI_OLD_BIN="$dir/old" MEILI_NEW_BIN="$dir/new" uv run pytest -q tests/test_meili_upgrade.py
