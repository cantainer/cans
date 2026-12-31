#!/usr/bin/env bash
# ci/omg.py is a copy of cantainer's dev/omg.py (one implementation for both repositories), at
# the cantainer commit in ci/omg.ref: this checks it byte for byte. To update, copy the file
# from that commit and change the ref in the same reviewed pull request.
#
#   ci/omg-sync.sh          check (the recipes job)
#   ci/omg-sync.sh --update copy dev/omg.py from the commit in ci/omg.ref over ci/omg.py
set -euo pipefail
cd "$(dirname "$0")/.."
ref=$(tr -d '[:space:]' < ci/omg.ref)
[[ "$ref" =~ ^[0-9a-f]{40}$ ]] || { echo "omg-sync: ci/omg.ref isn't a commit (40 hex digits): $ref" >&2; exit 1; }
url="https://raw.githubusercontent.com/cantainer/cantainer/$ref/dev/omg.py"
upstream=$(mktemp)
trap 'rm -f "$upstream"' EXIT
curl -fsSL --retry 3 -o "$upstream" "$url"
if [ "${1:-}" = --update ]; then
  cp "$upstream" ci/omg.py
  chmod +x ci/omg.py
  echo "omg-sync: ci/omg.py is now dev/omg.py at $ref"
  exit 0
fi
if ! cmp -s "$upstream" ci/omg.py; then
  echo "::error::ci/omg.py differs from cantainer's dev/omg.py at $ref: run ci/omg-sync.sh --update, or change the ref" >&2
  exit 1
fi
echo "omg-sync: ci/omg.py is dev/omg.py at $ref"
