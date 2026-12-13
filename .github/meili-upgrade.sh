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
fetch() {  # <Dockerfile> <name>: that Dockerfile's amd64 binary, verified against its checksum
  local version sum
  version=$(sed -n 's/^ARG MEILI_VERSION=//p' "$1")
  sum=$(sed -n 's/.*amd64) a=amd64; *sum=\([0-9a-f]\{64\}\).*/\1/p' "$1")
  [[ $version && $sum ]]
  curl -fsSL --retry 3 -o "$dir/$2" \
    "https://github.com/meilisearch/meilisearch/releases/download/$version/meilisearch-linux-amd64"
  echo "$sum  $dir/$2" | sha256sum -c -
  chmod +x "$dir/$2"
}
fetch "$base" old
fetch Dockerfile new
MEILI_OLD_BIN="$dir/old" MEILI_NEW_BIN="$dir/new" uv run pytest -q tests/test_meili_upgrade.py
