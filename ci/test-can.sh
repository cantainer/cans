#!/usr/bin/env bash
# One recipe's checks in build.yml's test job, step by step. On Linux each part is a step of a
# job per recipe and architecture; on macOS, ci/darwin.sh runs all four for each recipe in turn
# on one runner.
#
#   ci/test-can.sh test NAME CAN   [test], the recipe's test.py and db-test.toml (ci/db-test.py),
#                                  and (Linux) the same test under
#                                  `cant lint`; the SBOMs as installed go to $RUNNER_TEMP/sbom/NAME
#   ci/test-can.sh osv  NAME       the known advisories in those SBOMs, a Markdown table on stdout
#   ci/test-can.sh omg  NAME       OMG Security's view of those SBOMs (report only), Markdown on
#                                  stdout; needs OMG_API_KEY for the account's rate limit
#   ci/test-can.sh scan NAME CAN   the recipe's scanners (ci/scanners.toml) on the can, then the
#                                  gate: fails on a blocking finding accepted.toml doesn't name
#   ci/test-can.sh canx NAME CAN   pushed to the registry on 127.0.0.1:5000 (started by the
#                                  caller), approved, and tested again through canx
#   ci/test-can.sh rights NAME CAN what the can may do against the published can's (pull
#                                  requests): a table in the summary; fails on a right added
#                                  that recipes/NAME/accepted-rights.toml doesn't name
#
# ARCH (amd64, arm64 or darwin) names the row in the job summary.
set -euo pipefail
cd "$(dirname "$0")/.."
step=${1:?step} name=${2:?recipe}
arch=${ARCH:?set ARCH to amd64, arm64 or darwin}
summary=${GITHUB_STEP_SUMMARY:-/dev/null}
sboms="${RUNNER_TEMP:?}/sbom/$name"
canfile="recipes/$name/Canfile"

case "$step" in
test)
  can=${3:?can}
  XDG_DATA_HOME=$(mktemp -d)
  export XDG_DATA_HOME
  cant inspect "$can"
  python3 -I ci/can-test.py "$canfile" "$can"
  # A recipe's own checks beyond [test] (recipes/qwen3-0.6b/test.py: against the engine's
  # native build), with the same arguments.
  if [ -f "recipes/$name/test.py" ]; then
    python3 -I "recipes/$name/test.py" "$canfile" "$can"
  fi
  # Against a real database (ci/db-test.py), for a recipe with a db-test.toml.
  if [ -f "recipes/$name/db-test.toml" ]; then
    python3 -I ci/db-test.py "$canfile" "$can" "recipes/$name/db-test.toml"
  fi
  # The same test under `cant lint`: what the sandbox refused and what the label grants
  # unused, into the job summary. Report-only (gating is PLAN-MCP-CANS.md 7.6). Not on macOS
  # yet: `cant lint` is Linux-only until cantainer's step 12.10.
  if [ "$arch" = darwin ]; then
    echo "cant lint: Linux only for now"
  elif CAN_TEST_RUNNER=lint python3 -I ci/can-test.py "$canfile" "$can" \
      && sarif=$(ls -t "$XDG_DATA_HOME"/cantainer/cans/*/reports/*-lint.sarif | head -n 1); then
    {
      echo "### Label lint: $name ($arch)"
      jq -r '.runs[0].results[] | "- `\(.ruleId)` \(.message.text)"' "$sarif"
    } >> "$summary"
  else
    echo "::warning::cant lint couldn't run $name's test"
  fi
  # Its SBOM as installed for this platform, for the OSV table.
  mkdir -p "$sboms"
  for s in "$XDG_DATA_HOME"/cantainer/cans/*/sbom.json; do
    cp "$s" "$sboms/$(basename "$(dirname "$s")").json"
  done
  ;;
osv)
  python3 -I ci/osv.py "$sboms"/*.json
  ;;
omg)
  for s in "$sboms"/*.json; do
    python3 -I ci/omg.py sbom "$s"
  done
  ;;
scan)
  # The scanners run by `cant scan` on the can as built (the bytes the reports job attests
  # after the push). A scan that can't finish fails here. --skip-unbuilt: a scanner can
  # without a build for this platform yet (the scanners' first darwin builds) is skipped with
  # a warning; the reports job never skips.
  can=${3:?can}
  XDG_DATA_HOME=$(mktemp -d)
  XDG_CONFIG_HOME=$(mktemp -d)
  export XDG_DATA_HOME XDG_CONFIG_HOME
  for scanner in $(ci/scan-setup.sh --skip-unbuilt "$name"); do
    cant scan "$can" "$scanner"
  done
  gate=$(mktemp)
  python3 -I ci/gate.py "$name" "$XDG_DATA_HOME"/cantainer/cans/*/reports/*.sarif > "$gate" \
    && status=0 || status=$?
  cat "$gate"
  sed "s/^### Gate: .*/&, $arch/" "$gate" >> "$summary"
  exit "$status"
  ;;
canx)
  # A local registry (plain HTTP), trusted for unsigned cans by a policy entry. A registry can
  # runs only once approved: `cant approve` pulls it (checking the policy) and approves its
  # rights, since CI has no terminal to ask on. Everything canx says must stay off the MCP
  # stdout.
  can=${3:?can}
  XDG_DATA_HOME=$(mktemp -d)
  XDG_CONFIG_HOME=$(mktemp -d)
  export XDG_DATA_HOME XDG_CONFIG_HOME
  mkdir -p "$XDG_CONFIG_HOME/cantainer"
  printf '[[trust]]\nmatch = "localhost:5000/*"\nsignature = "none"\n' \
    > "$XDG_CONFIG_HOME/cantainer/policy.toml"
  ref="localhost:5000/cans/$name:test"
  for _ in $(seq 30); do curl -fs http://127.0.0.1:5000/v2/ >/dev/null && break; sleep 1; done
  cant push --quiet "$can" "$ref"
  cant approve "$ref"
  CAN_TEST_RUNNER=canx python3 -I ci/can-test.py "$canfile" "$ref"
  if [ -f "recipes/$name/test.py" ]; then
    CAN_TEST_RUNNER=canx python3 -I "recipes/$name/test.py" "$canfile" "$ref"
  fi
  if [ -f "recipes/$name/db-test.toml" ]; then
    CAN_TEST_RUNNER=canx python3 -I ci/db-test.py "$canfile" "$ref" "recipes/$name/db-test.toml"
  fi
  ;;
rights)
  # The published can, pulled as anyone would (its signature checked against the built-in
  # rule), is ghcr.io/cantainer/NAME:latest, or, for a version that isn't all numbers (a
  # pre-release such as 0.0.1a9, which ci/tags.py tags only as itself), the recipe's own
  # version. GHCR refuses a pull token for a package that doesn't exist (403): a recipe never
  # published, whose every right is new.
  can=${3:?can}
  XDG_DATA_HOME=$(mktemp -d)
  XDG_CONFIG_HOME=$(mktemp -d)
  export XDG_DATA_HOME XDG_CONFIG_HOME
  new=$(mktemp) old=$(mktemp) out=$(mktemp)
  cant inspect --json "$can" > "$new"
  ref="ghcr.io/cantainer/$name:latest"
  code=$(curl -s -o /dev/null -w '%{http_code}' "https://ghcr.io/token?scope=repository:cantainer/$name:pull")
  if [ "$code" = 403 ]; then
    echo "$ref: not published yet"
    published=()
  else
    token=$(curl -s "https://ghcr.io/token?scope=repository:cantainer/$name:pull" | jq -r '.token')
    tags=$(curl -sf -H "Authorization: Bearer $token" \
      "https://ghcr.io/v2/cantainer/$name/tags/list" | jq -r '.tags[]?')
    if ! grep -qx latest <<< "$tags"; then
      version=$(python3 -I -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["version"])' "$canfile")
      if ! grep -qxF "$version" <<< "$tags"; then
        echo "::error::ghcr.io/cantainer/$name has neither a latest tag nor $version to compare with"
        exit 1
      fi
      ref="ghcr.io/cantainer/$name:$version"
    fi
    cant pull --quiet "$ref"
    cant inspect --json "$ref" > "$old"
    published=("$old")
  fi
  python3 -I ci/rights.py "$name" "$new" "${published[@]}" > "$out" && status=0 || status=$?
  cat "$out"
  sed "s/^### Rights: .*/&, $arch/" "$out" >> "$summary"
  exit "$status"
  ;;
*)
  echo "test-can.sh: unknown step $step (test, osv, omg, scan, canx or rights)" >&2
  exit 2
  ;;
esac
