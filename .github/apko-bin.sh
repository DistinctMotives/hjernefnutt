#!/usr/bin/env bash
# Download apko into <dir>, verified against its checksum. Dependabot doesn't see this pin, so bump the version and
# checksum (from the release's checksums.txt) by hand now and then. Usage: apko-bin.sh <dir>
set -euo pipefail
version=1.5.7
case "$(uname -m)" in  # the runner's own architecture: amd64 runners, and the arm64 one in test.yml
  x86_64)  arch=amd64; sum=dcc9939ed8d7385483d93b1e2170e17cc7c591a45e6594cd53c79a5b4acf1b5d ;;
  aarch64) arch=arm64; sum=5a34c56cd1bb5f92af56a11e7ee79677a23f0aa3a15c59dd5c4696cd55916af4 ;;
  *) echo "apko-bin.sh: unsupported architecture $(uname -m)" >&2; exit 1 ;;
esac
cd "$1"
curl -fsSL --retry 3 -o apko.tar.gz "https://github.com/chainguard-dev/apko/releases/download/v$version/apko_${version}_linux_${arch}.tar.gz"
echo "$sum  apko.tar.gz" | sha256sum -c -
tar xzf apko.tar.gz --strip-components=1
