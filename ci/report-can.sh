#!/usr/bin/env bash
# One pushed can's reports in build.yml's reports job. On Linux each part is a step of a job per
# recipe and architecture; on macOS, ci/darwin.sh runs both for each recipe in turn on one
# runner.
#
#   ci/report-can.sh attest NAME REF   scan REF (by digest) with the recipe's scanners, attest
#                                      each new report with cosign, keyless, and check that the
#                                      attestations can be pulled; SARIF copies in sarif/NAME/
#   ci/report-can.sh check  NAME REF   pull REF as anyone would (no token) and see the reports;
#                                      on macOS also run it through canx (the push job does
#                                      that on Linux)
#
# attest needs IDENTITY (this workflow's signing identity), REGISTRY_USER and REGISTRY_TOKEN.
# ARCH is amd64, arm64 or darwin.
set -euo pipefail
cd "$(dirname "$0")/.."
step=${1:?step} name=${2:?recipe} ref=${3:?ref}
arch=${ARCH:?set ARCH to amd64, arm64 or darwin}
main=https://github.com/cantainer/cans/.github/workflows/build.yml@refs/heads/main

case "$step" in
attest)
  XDG_DATA_HOME=$(mktemp -d)
  XDG_CONFIG_HOME=$(mktemp -d)
  export XDG_DATA_HOME XDG_CONFIG_HOME
  cant pull --quiet "$ref"
  scanners=()
  # The recipe's scanners (ci/scanners.toml), set up as the test job does.
  for definition in $(ci/scan-setup.sh "$name"); do
    # Attested by this workflow for this platform already (a re-run): skip it.
    done_already=$(cant scan --list --json "$ref" | jq --arg s "$definition" --arg id "$IDENTITY" \
      '[.[] | select(.definition.name == $s and .from.signer == $id)] | length')
    if [ "$done_already" != 0 ]; then
      echo "$definition: attested already"
      continue
    fi
    cant scan "$ref" "$definition"
    scanners+=("$definition")
    # For code scanning.
    mkdir -p "sarif/$name"
    cp "$(ls -t "$XDG_DATA_HOME"/cantainer/cans/*/reports/*-"$definition".sarif | head -n 1)" \
      "sarif/$name/$definition.sarif"
  done
  [ ${#scanners[@]} -gt 0 ] || exit 0
  printf '%s' "$REGISTRY_TOKEN" | cosign login ghcr.io -u "$REGISTRY_USER" --password-stdin
  predicates=$(mktemp) report=$(mktemp)
  cant scan --predicate "$ref" > "$predicates"
  # Another platform's job attests the same index at the same time, and GHCR's referrers tag
  # is rewritten whole: one push can drop the other's. So look the way anyone would, in an
  # empty store, and attest again what went missing.
  for attempt in 1 2 3; do
    for definition in "${scanners[@]}"; do
      jq -c --arg s "$definition" '.[] | select(.record.definition.name == $s)' "$predicates" \
        | while read -r predicate; do
        printf '%s' "$predicate" > "$report"
        cosign attest --yes --type https://cantainer.github.io/cantainer/spec/report/v1 \
          --predicate "$report" "$ref"
      done
    done
    missing=()
    check=$(mktemp -d)
    XDG_DATA_HOME=$check cant pull --quiet "$ref" > /dev/null
    for definition in "${scanners[@]}"; do
      found=$(XDG_DATA_HOME=$check cant scan --list --json "$ref" | jq --arg s "$definition" --arg id "$IDENTITY" \
        '[.[] | select(.definition.name == $s and .from.signer == $id)] | length')
      [ "$found" != 0 ] || missing+=("$definition")
    done
    [ ${#missing[@]} -gt 0 ] || exit 0
    echo "attempt $attempt: no attested report yet for ${missing[*]}"
    scanners=("${missing[@]}")
    sleep $((attempt * 10))
  done
  exit 1
  ;;
check)
  XDG_DATA_HOME=$(mktemp -d)
  XDG_CONFIG_HOME=$(mktemp -d)
  export XDG_DATA_HOME XDG_CONFIG_HOME
  unset CANT_REGISTRY_USER CANT_REGISTRY_TOKEN
  pulled=$(mktemp)
  cant pull --quiet "$ref" | tee "$pulled"
  grep -q "^reports: [1-9][0-9]* signed by $main" "$pulled"
  cant inspect "$ref" | sed -n '/^reports:/,/^---/p' | head -n 5
  if [ "$arch" = darwin ]; then
    grep -q "^signature: signed by $main " "$pulled"
    cant approve "$ref"
    CAN_TEST_RUNNER=canx python3 -I ci/can-test.py "recipes/$name/Canfile" "$ref"
  fi
  ;;
*)
  echo "report-can.sh: unknown step $step (attest or check)" >&2
  exit 2
  ;;
esac
