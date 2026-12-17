#!/usr/bin/env bash
# A throwaway OCI registry on 127.0.0.1:5000 (plain HTTP) for the test job's canx step on macOS,
# where the runners have no Docker: zot, a pinned release with its checksum checked (the same as
# cantainer's dev/registry.sh). Linux runners use Docker's registry image instead (build.yml).
#
#   ci/registry.sh    # download, check, start in the background, wait until it answers
set -euo pipefail

case "$(uname -s)/$(uname -m)" in
Darwin/arm64)
  version=2.1.24
  asset=zot-darwin-arm64
  sha=4c3f68ed783aee768bca52293db9e6bb8b7813cd7cb161a7977023037b34acef
  ;;
*) echo "registry.sh: macOS on Apple silicon only (Linux runners use Docker)" >&2; exit 1 ;;
esac

dir=$(mktemp -d)
curl -fsSL -o "$dir/zot" "https://github.com/project-zot/zot/releases/download/v$version/$asset"
echo "$sha  $dir/zot" | shasum -a 256 -c --quiet -
chmod 0755 "$dir/zot"
mkdir "$dir/data"
cat >"$dir/config.json" <<JSON
{
  "distSpecVersion": "1.1.1",
  "storage": { "rootDirectory": "$dir/data", "gc": false },
  "http": { "address": "127.0.0.1", "port": "5000" },
  "log": { "level": "warn" }
}
JSON
"$dir/zot" serve "$dir/config.json" >"$dir/log" 2>&1 &
for _ in $(seq 100); do
  if curl -fsS http://127.0.0.1:5000/v2/ >/dev/null 2>&1; then
    echo "zot v$version on 127.0.0.1:5000"
    exit 0
  fi
  sleep 0.1
done
echo "registry.sh: zot didn't start; its log:" >&2
cat "$dir/log" >&2
exit 1
