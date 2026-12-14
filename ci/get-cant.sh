#!/bin/sh
# Puts a `cant` built from cantainer commit, branch or tag CANTAINER_REF on PATH for the rest of
# the job ($GITHUB_PATH), to try changes to `cant build` before they're released. Allow lists
# then limit ports only (no AppArmor profile). Releases come from cantainer/setup-cant instead.
set -eu

: "${CANTAINER_REF:?get-cant: CANTAINER_REF is not set (releases come from cantainer/setup-cant)}"
bin="$RUNNER_TEMP/cant-bin"
mkdir -p "$bin"
src="$RUNNER_TEMP/cantainer"
git clone --quiet https://github.com/cantainer/cantainer "$src"
git -C "$src" -c advice.detachedHead=false checkout --quiet "$CANTAINER_REF"
(cd "$src" && cargo build --release --locked -p cantainer)
cp "$src/target/release/cant" "$bin/cant"
ln -sf cant "$bin/canx"
"$bin/cant" --version
echo "$bin" >> "$GITHUB_PATH"
