#!/usr/bin/env bash
# Sends each SARIF file in a directory to code scanning, one upload per file, through the REST
# API (POST /repos/{repo}/code-scanning/sarifs). build.yml's reports-to-code-scanning uses it:
# code scanning refuses an upload of more than 20 runs, and upload-sarif sends a directory as
# one upload. Each file's runs carry their own category (runs[].automationDetails.id, set by the
# reports job and ci/darwin.sh: recipe/arch/).
#
#   ci/upload-sarif.sh DIR
#
# Needs GH_TOKEN (security-events: write), GITHUB_REPOSITORY, GITHUB_SHA and GITHUB_REF. Prints
# one line per file; fails if any upload is refused, after trying all of them.
set -euo pipefail
dir=${1:?directory of SARIF files}
: "${GITHUB_REPOSITORY:?}" "${GITHUB_SHA:?}" "${GITHUB_REF:?}"
failed=0
out=$(mktemp) err=$(mktemp)
for f in "$dir"/*.sarif; do
  [ -e "$f" ] || continue
  runs=$(jq '.runs | length' "$f")
  if [ "$runs" -gt 20 ]; then
    echo "::error::$f has $runs runs; code scanning takes at most 20 in one upload"
    failed=1
    continue
  fi
  # The API takes the SARIF gzip-compressed and base64-encoded, in a JSON body read from stdin
  # (a can's reports can be larger than an argument may be).
  if gzip -c "$f" | base64 | tr -d '\n' \
      | jq -R --arg sha "$GITHUB_SHA" --arg ref "$GITHUB_REF" \
          '{commit_sha: $sha, ref: $ref, sarif: .}' \
      | gh api --method POST "repos/$GITHUB_REPOSITORY/code-scanning/sarifs" --input - \
          --jq '"\(.id)"' > "$out" 2> "$err"; then
    echo "$(basename "$f"): $runs runs uploaded ($(cat "$out"))"
  else
    echo "::warning::$(basename "$f"): upload refused: $(cat "$err")"
    failed=1
  fi
done
exit "$failed"
