#!/usr/bin/env bash
# The macOS row of build.yml's test and reports jobs: every recipe of the run that has a darwin
# build, on a single macos-15 runner. macOS runners are scarce (five at a time on GitHub's Free
# plan), so a job per recipe queued for long; Linux keeps a job per recipe.
#
# Inside the job, recipes run side by side, DARWIN_JOBS at a time (default: twice the CPUs;
# the tests mostly wait on processes starting and on the network). A recipe with its own
# test.py (qwen3-0.6b: speed against native) runs alone afterwards, so its neighbours don't
# skew what it measures. A failing recipe doesn't stop the others. Each recipe's output and
# summary sections are kept apart and shown in order at the end (a log group each, a table
# row each), and the job fails if any recipe did.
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
work=${RUNNER_TEMP:?}/darwin

test_one() {
  local name=$1 dir=$work/$1
  gh run download "$GITHUB_RUN_ID" -R "$GITHUB_REPOSITORY" -n "$name" -D "$dir" || return 1
  tar -xf "$dir/can.tar" -C "$dir" || return 1
  local can=$dir/$name.can
  ci/test-can.sh test "$name" "$can" || return 1
  # The advisories in the summary; the gate (scan) decides on them.
  ci/test-can.sh osv "$name" >> "$GITHUB_STEP_SUMMARY" || echo "::warning::$name: the OSV table failed"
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

# One recipe, run by xargs below: its output to out/NAME.log, its summary sections to
# out/NAME.md, its result and time to out/NAME.result, one line on stdout when it's done.
if [ "${1:-}" = --one ]; then
  mode=$2 name=$3 out=$work/out start=$SECONDS
  export ARCH=darwin GITHUB_STEP_SUMMARY=$out/$name.md
  # Its files and temporary directories in a directory of its own, removed after.
  export TMPDIR=$work/$name/tmp
  mkdir -p "$TMPDIR"
  if "${mode}_one" "$name" > "$out/$name.log" 2>&1; then result=passed; else result=failed; fi
  rm -rf "${work:?}/$name" "${RUNNER_TEMP:?}/sbom/$name"
  echo "$result $((SECONDS - start))" > "$out/$name.result"
  echo "$name: $result ($((SECONDS - start)) s)"
  exit 0
fi

mode=${1:?test or reports} names=$(jq -r '.[]' <<<"${2:?names}")
summary=${GITHUB_STEP_SUMMARY:-/dev/null}
case "$mode" in
test) ci/registry.sh ;;
reports) ;;
*) echo "darwin.sh: test or reports, not $mode" >&2; exit 2 ;;
esac
jobs=${DARWIN_JOBS:-$(( $(sysctl -n hw.ncpu) * 2 ))}
mkdir -p "$work/out"
shared=() alone=()
for name in $names; do
  if [ "$mode" = test ] && [ -f "recipes/$name/test.py" ]; then alone+=("$name"); else shared+=("$name"); fi
done
echo "$jobs at a time: ${shared[*]:-none}; then alone: ${alone[*]:-none}"
if [ ${#shared[@]} -gt 0 ]; then
  printf '%s\n' "${shared[@]}" | xargs -P "$jobs" -n 1 "$0" --one "$mode"
fi
if [ ${#alone[@]} -gt 0 ]; then
  printf '%s\n' "${alone[@]}" | xargs -P 1 -n 1 "$0" --one "$mode"
fi

failed=() rows=()
for name in $names; do
  read -r result secs < "$work/out/$name.result" 2>/dev/null || { result=failed secs="?"; }
  echo "::group::$name: $result ($secs s)"
  cat "$work/out/$name.log" 2>/dev/null || true
  echo "::endgroup::"
  cat "$work/out/$name.md" >> "$summary" 2>/dev/null || true
  if [ "$result" != passed ]; then
    failed+=("$name")
    echo "::error::$name failed on darwin/arm64 ($mode)"
  fi
  rows+=("| $name | $result | $secs s |")
done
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
