#!/usr/bin/env bash
# Download the amd64 Meilisearch a Dockerfile pins, verified against its checksum. Usage: meili-bin.sh <Dockerfile> <out>
set -euo pipefail
version=$(sed -n 's/^ARG MEILI_VERSION=//p' "$1")
sum=$(sed -n 's/.*amd64) a=amd64; *sum=\([0-9a-f]\{64\}\).*/\1/p' "$1")
[[ $version && $sum ]]
curl -fsSL --retry 3 -o "$2" "https://github.com/meilisearch/meilisearch/releases/download/$version/meilisearch-linux-amd64"
echo "$sum  $2" | sha256sum -c -
chmod +x "$2"
