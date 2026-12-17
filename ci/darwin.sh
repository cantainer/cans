#!/usr/bin/env bash
# The macOS row of build.yml's test and reports jobs: every recipe of the run that has a darwin
# build, one after another on a single macos-15 runner. macOS runners are scarce (five at a time
# on GitHub's Free plan), so a job per recipe queued for long; Linux keeps a job per recipe.
# A failing recipe doesn't stop the others: each gets a log group and a line in the job
# summary, and the job fails at the end if any did.
#
#   ci/darwin.sh test    NAMES_JSON   ci/test-can.sh's four steps on each merged can, which is
#                                     downloaded from this run (gh, GH_TOKEN with actions: read)
#   ci/darwin.sh reports NAMES_JSON   ci/report-can.sh attest and check on each pushed can, by
#                                     the digest in digest/NAME (the push job's artifacts);
#                                     the SARIF copies end up in sarif-darwin/ for code scanning
#
# NAMES_JSON: the recipes, as ci/recipes.py --darwin prints them.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:?test or reports} names=$(jq -r '.[]' <<<"${2:?names}")
export ARCH=darwin
summary=${GITHUB_STEP_SUMMARY:-/dev/null}
work=${RUNNER_TEMP:?}/darwin

test_one() {
  local name=$1 dir=$work/$1
  gh run download "$GITHUB_RUN_ID" -R "$GITHUB_REPOSITORY" -n "$name" -D "$dir" || return 1
  tar -xf "$dir/can.tar" -C "$dir" || return 1
  local can=$dir/$name.can
  ci/test-can.sh test "$name" "$can" || return 1
  # The advisories in the summary; the gate (scan) decides on them.
  ci/test-can.sh osv "$name" >> "$summary" || echo "::warning::$name: the OSV table failed"
  ci/test-can.sh scan "$name" "$can" || return 1
  ci/test-can.sh canx "$name" "$can" || return 1
}

reports_one() {
  local name=$1
  local digest ref
  digest=$(cat "digest/$name") || return 1
  ref="ghcr.io/cantainer/$name@$digest"
  ci/report-can.sh attest "$name" "$ref" || return 1
  ci/report-can.sh check "$name" "$ref" || return 1
}

case "$mode" in
test) ci/registry.sh ;;
reports) ;;
*) echo "darwin.sh: test or reports, not $mode" >&2; exit 2 ;;
esac

failed=()
rows=()
for name in $names; do
  echo "::group::$name"
  start=$SECONDS
  # Each recipe's files and temporary directories in a directory of its own, removed after
  # (the runner's disk holds one can at a time, qwen3's model included).
  mkdir -p "$work/$name/tmp"
  if TMPDIR=$work/$name/tmp "${mode}_one" "$name"; then
    result=passed
  else
    result=failed
    failed+=("$name")
  fi
  rm -rf "${work:?}/$name" "${RUNNER_TEMP:?}/sbom/$name"
  echo "::endgroup::"
  [ "$result" = passed ] || echo "::error::$name failed on darwin/arm64 ($mode)"
  rows+=("| $name | $result | $((SECONDS - start)) s |")
done
# After the loop: each recipe's own sections (OSV, the gate) went to the summary in between.
{
  echo "### darwin/arm64 ($mode)"
  echo
  echo "| recipe | result | time |"
  echo "| --- | --- | --- |"
  printf '%s\n' "${rows[@]}"
} >> "$summary"

if [ "$mode" = reports ] && [ -d sarif ]; then
  # One upload for every recipe: each run gets its own category (recipe/darwin), the one the
  # Linux rows give through upload-sarif's input.
  mkdir -p sarif-darwin
  for f in sarif/*/*.sarif; do
    [ -e "$f" ] || continue
    recipe=$(basename "$(dirname "$f")")
    jq --arg id "$recipe/darwin/" '.runs[].automationDetails = {id: $id}' "$f" \
      > "sarif-darwin/$recipe-$(basename "$f")"
  done
fi

if [ ${#failed[@]} -gt 0 ]; then
  echo "failed on darwin/arm64: ${failed[*]}" >&2
  exit 1
fi
