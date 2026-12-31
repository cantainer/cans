#!/usr/bin/env bash
# Every published can, rescanned by OMG Security (omg-rescan.yml, weekly): advisories change
# while a can doesn't. Pulled as anyone would (no token), scanned with `cant scan CAN omg`
# (scanners/omg.toml), then removed. Report only: a Markdown table on stdout, and each can's
# SARIF in sarif-rescan/NAME.sarif (category rescan/NAME/ARCH/) for code scanning. These reports
# aren't signed: the signed ones change only when build.yml publishes a can.
#
#   ci/omg-rescan.sh [NAME...]    every can of Can Hub's catalog, or those named
#
# Needs cant, and OMG_API_KEY for the account's rate limit. A can that can't be pulled or
# scanned is listed as such (never as clean); the script fails only when it can't start.
set -euo pipefail
cd "$(dirname "$0")/.."
arch=$(uname -m | sed 's/x86_64/amd64/; s/aarch64/arm64/')
XDG_DATA_HOME=$(mktemp -d) XDG_CONFIG_HOME=$(mktemp -d)
export XDG_DATA_HOME XDG_CONFIG_HOME
unset CANT_REGISTRY_USER CANT_REGISTRY_TOKEN
index=$(mktemp)
curl -fsSL --retry 3 -o "$index" https://cantainer.github.io/cans/index.json
# name and latest version of each can, checked to be plain names and versions.
mapfile -t cans < <(python3 -I - "$index" "$@" <<'PY'
import json, re, sys
want = set(sys.argv[2:])
for c in json.load(open(sys.argv[1]))["cans"]:
    name, latest = c.get("name", ""), c.get("latest", "")
    if re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", latest):
        if not want or name in want:
            print(name, latest)
PY
)
[ ${#cans[@]} -gt 0 ] || { echo "omg-rescan: no can to scan" >&2; exit 1; }
# The cans-omg cant (and the definitions); the scanner cans it pulls aren't used here.
ci/scan-setup.sh "${cans[0]%% *}" > /dev/null
mkdir -p sarif-rescan
echo "### OMG Security: every published can, rescanned ($arch)"
echo
echo "Report only (monitoring mode). Signed reports change only when a can is published again."
echo
echo "| Can | Version | Verdict | Results | Note |"
echo "|---|---|---|---|---|"
for line in "${cans[@]}"; do
  name=${line%% *} version=${line#* }
  ref="ghcr.io/cantainer/$name:$version"
  if ! cant pull --quiet "$ref" > /dev/null 2>&1; then
    echo "| $name | $version | incomplete | - | couldn't be pulled |"
    continue
  fi
  if ! cant scan "$ref" omg > /dev/null 2>&1; then
    echo "| $name | $version | incomplete | - | the scan failed |"
    cant rm "$ref" > /dev/null 2>&1 || true
    continue
  fi
  sarif=$(ls -t "$XDG_DATA_HOME"/cantainer/cans/*/reports/*-omg.sarif | head -n 1)
  jq --arg id "rescan/$name/$arch/" '.runs |= map(.automationDetails = {id: $id})' "$sarif" \
    > "sarif-rescan/$name.sarif"
  jq -r --arg name "$name" --arg version "$version" '
    .runs[0] as $r
    | ($r.invocations[0].toolExecutionNotifications // [] | map(.message.text) | first // "") as $why
    | "| \($name) | \($version) | \($r.properties.verdict // "?") | \($r.results | length) | \($why | gsub("[|\n]"; " ") | .[0:140]) |"
  ' "sarif-rescan/$name.sarif"
  cant rm "$ref" > /dev/null 2>&1 || true
done
