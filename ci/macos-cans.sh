#!/usr/bin/env bash
# Which cans build.yml's push job publishes, from how test-darwin ended in this run attempt:
#
#   full   test-darwin passed, or was skipped because no recipe of the run has a darwin build:
#          the cans with every platform (artifact NAME);
#   linux  no macOS runner picked test-darwin up (GitHub cancels it after about 15 minutes with
#          "The job was not acquired by Runner of type hosted even after multiple attempts"): the
#          Linux-only cans (artifact NAME-linux) go out now, and retry-macos.yml re-runs
#          test-darwin later, which re-runs the push with the full cans;
#   blocked  anything else (a real macOS failure, a cancel by hand): nothing is pushed.
#
#   ci/macos-cans.sh RESULT    # RESULT: needs.test-darwin.result; prints full, linux or blocked
#
# A job no runner picked up reaches the jobs that need it as `abandoned` (the jobs API calls it
# `cancelled`): both are checked for the annotation.
#
# Needs GH_TOKEN (actions: read, checks: read), GITHUB_REPOSITORY, GITHUB_RUN_ID and
# GITHUB_RUN_ATTEMPT for the cancelled case.
set -euo pipefail
result=${1:?usage: ci/macos-cans.sh RESULT}

api() {
  local i
  for i in 1 2 3 4 5; do
    if gh api "$@"; then return 0; fi
    sleep $((i * 10))
  done
  return 1
}

case "$result" in
success | skipped) echo full ;;
cancelled | abandoned)
  job=$(api "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT/jobs?per_page=30" \
    --paginate --jq '.jobs[] | select(.name == "test-darwin") | .id' | head -n 1)
  notes=""
  [ -z "$job" ] || notes=$(api "repos/$GITHUB_REPOSITORY/check-runs/$job/annotations" --jq '.[].message') || notes=""
  if grep -q "not acquired by Runner" <<< "$notes"; then echo linux; else echo blocked; fi
  ;;
*) echo blocked ;;
esac
