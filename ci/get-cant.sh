#!/bin/sh
# Puts a `cant` built from cantainer commit, branch or tag CANTAINER_REF on PATH for the rest of
# the job ($GITHUB_PATH), to try changes to `cant build` before they're released. On Linux it is
# installed as setup-cant installs a release (`cant install --system` into a directory only root
# can write, with the AppArmor profile Ubuntu needs), so allow lists limit hosts there too; on
# macOS they always do. Releases come from cantainer/setup-cant instead.
set -eu

: "${CANTAINER_REF:?get-cant: CANTAINER_REF is not set (releases come from cantainer/setup-cant)}"
bin="$RUNNER_TEMP/cant-bin"
mkdir -p "$bin"
src="$RUNNER_TEMP/cantainer"
git clone --quiet https://github.com/cantainer/cantainer "$src"
git -C "$src" -c advice.detachedHead=false checkout --quiet "$CANTAINER_REF"
(cd "$src" && cargo build --release --locked -p cantainer)
if [ "$(uname -s)" = Linux ]; then
  bin=/usr/lib/cantainer/bin
  sudo install -d -m 0755 -o root -g root /usr/lib/cantainer "$bin"
  sudo "$src/target/release/cant" install --system --dir "$bin" --force
else
  cp "$src/target/release/cant" "$bin/cant"
  ln -sf cant "$bin/canx"
fi
"$bin/cant" --version
"$bin/cant" check
echo "$bin" >> "$GITHUB_PATH"
