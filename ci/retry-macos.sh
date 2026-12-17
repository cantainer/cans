#!/usr/bin/env bash
# Re-runs a build run whose only trouble is GitHub's shortage of macOS runners: a job that no
# macOS runner picked up is cancelled after about 15 minutes with the annotation "The job was
# not acquired by Runner of type hosted even after multiple attempts". Used by
# .github/workflows/retry-macos.yml when a build run ends badly.
#
#   ci/retry-macos.sh RUN_ID            # say what it would do (no changes)
#   ci/retry-macos.sh RUN_ID --rerun    # wait, re-run the run's failed jobs, wait for that
#                                       # attempt to finish, and again, up to the cap
#
# A run is retried only when every failed or cancelled job of its latest attempt was such a
# cancellation: a real failure, a cancel by hand or by a newer push (no annotation), or a
# timeout is left to a person. `gh run rerun --failed` re-runs those jobs and the ones that
# depend on them, in the same run: after test-darwin, build.yml's `macos` verdict, the push
# (now with the cans of every platform, where the first attempt published Linux-only ones),
# signing and the reports. The wait before each retry grows
# (10, 20, 40, 60 minutes); after MAX_ATTEMPTS attempts in all the run stays red. Needs GH_TOKEN
# with actions: write (and checks: read for the annotations); GITHUB_REPOSITORY names the repo.
set -euo pipefail
run=${1:?usage: ci/retry-macos.sh RUN_ID [--rerun]}
rerun=false
case "${2:-}" in
"") ;;
--rerun) rerun=true ;;
*) echo "retry-macos: unknown option $2" >&2; exit 2 ;;
esac
[[ "$run" =~ ^[0-9]+$ ]] || { echo "retry-macos: '$run' is not a run id" >&2; exit 2; }
repo=${GITHUB_REPOSITORY:-cantainer/cans}
max=${MAX_ATTEMPTS:-5}

# gh api with retries: the API answers 502 now and then.
api() {
  local i
  for i in 1 2 3 4 5; do
    if gh api "$@"; then return 0; fi
    sleep $((i * 10))
  done
  return 1
}

# The latest attempt's number and status.
state() {
  api "repos/$repo/actions/runs/$run" --jq '"\(.run_attempt) \(.status) \(.conclusion)"'
}

# Prints "retry" when every failed or cancelled job of attempt $1 is a runner shortage,
# else why not; one line per job on stderr.
verdict() {
  local attempt=$1 jobs id conclusion name notes
  # Small pages: a run has over a hundred jobs, and large pages are what the API fails on.
  if ! jobs=$(api --paginate "repos/$repo/actions/runs/$run/attempts/$attempt/jobs?per_page=30" \
    --jq '.jobs[] | select(.conclusion == "failure" or .conclusion == "cancelled"
      or .conclusion == "timed_out") | "\(.id)\t\(.conclusion)\t\(.name)"'); then
    echo "GitHub's API didn't list the run's jobs"
    return
  fi
  if [ -z "$jobs" ]; then
    echo "no failed or cancelled job"
    return
  fi
  while IFS=$'\t' read -r id conclusion name; do
    if ! notes=$(api "repos/$repo/check-runs/$id/annotations" --jq '.[].message'); then
      echo "GitHub's API didn't give $name's annotations"
      return
    fi
    if [ "$conclusion" = cancelled ] && grep -q "not acquired by Runner" <<< "$notes"; then
      echo "  $name: cancelled, no runner picked it up" >&2
    else
      echo "  $name: $conclusion" >&2
      echo "$name: $conclusion, not a runner shortage"
      return
    fi
  done <<< "$jobs"
  echo retry
}

while true; do
  read -r attempt status conclusion <<< "$(state)"
  echo "retry-macos: run $run, attempt $attempt: $status ${conclusion:-}"
  if [ "$status" != completed ]; then
    $rerun || { echo "retry-macos: still running"; exit 0; }
    sleep 120
    continue
  fi
  if [ "$conclusion" = success ]; then
    echo "retry-macos: the run passed"
    exit 0
  fi
  why=$(verdict "$attempt")
  case "$why" in
  retry) ;;
  "GitHub's API"*)
    echo "::error::retry-macos: run $run: $why; look at it by hand"
    exit 1
    ;;
  *)
    echo "retry-macos: not retrying ($why)"
    exit 0
    ;;
  esac
  if [ "$attempt" -ge "$max" ]; then
    echo "::error::retry-macos: run $run still found no macOS runner after $attempt attempts; re-run it by hand later"
    exit 1
  fi
  delay=$((10 * (1 << (attempt - 1))))
  [ "$delay" -le 60 ] || delay=60
  if ! $rerun; then
    echo "retry-macos: would wait $delay minutes, then re-run its failed jobs (attempt $((attempt + 1)) of $max)"
    exit 0
  fi
  echo "retry-macos: no macOS runner; waiting $delay minutes, then attempt $((attempt + 1)) of $max"
  sleep $((delay * 60))
  gh run rerun "$run" -R "$repo" --failed
  sleep 60
done
