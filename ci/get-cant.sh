#!/bin/sh
# Puts `cant` on PATH for the rest of the job ($GITHUB_PATH).
#
# CANTAINER_REF set: build it from that cantainer commit, branch or tag (to try changes to
# `cant build` before they're released). Otherwise: download release CANT_VERSION and check
# its tarball against SHA256SUMS, whose signature must be from CANTAINER_KEY.
set -eu

bin="$RUNNER_TEMP/cant-bin"
mkdir -p "$bin"

if [ -n "${CANTAINER_REF:-}" ]; then
    src="$RUNNER_TEMP/cantainer"
    git clone --quiet https://github.com/cantainer/cantainer "$src"
    git -C "$src" -c advice.detachedHead=false checkout --quiet "$CANTAINER_REF"
    (cd "$src" && cargo build --release --locked -p cantainer)
    cp "$src/target/release/cant" "$bin/cant"
else
    case "$(uname -m)" in
        x86_64) target=x86_64-unknown-linux-musl ;;
        aarch64) target=aarch64-unknown-linux-musl ;;
        *) echo "get-cant: no cant release for $(uname -m)" >&2; exit 1 ;;
    esac
    dl="$RUNNER_TEMP/cant-dl"
    mkdir -p "$dl"
    cd "$dl"
    base="https://github.com/cantainer/cantainer/releases/download/v$CANT_VERSION"
    tarball="cant-v$CANT_VERSION-$target.tar.gz"
    for f in "$tarball" SHA256SUMS SHA256SUMS.asc; do
        curl -fsSL --retry 5 --retry-all-errors --retry-delay 3 -o "$f" "$base/$f"
    done
    curl -fsSL --retry 5 --retry-all-errors --retry-delay 3 -o signing-key.asc https://cantainer.github.io/packages/signing-key.asc
    export GNUPGHOME="$dl/gnupg"
    mkdir -m 0700 "$GNUPGHOME"
    gpg --quiet --import signing-key.asc
    # The key from Pages must be the one the README names (VALIDSIG ends with the primary key's
    # fingerprint, also when a subkey signed), and it must have signed SHA256SUMS.
    gpg --status-fd 1 --verify SHA256SUMS.asc SHA256SUMS 2>/dev/null \
        | grep -Eq "^\[GNUPG:\] VALIDSIG .* $CANTAINER_KEY\$" \
        || { echo "get-cant: SHA256SUMS is not signed by $CANTAINER_KEY" >&2; exit 1; }
    grep " $tarball\$" SHA256SUMS | sha256sum -c -
    tar -xzf "$tarball" --strip-components=1 -C "$bin"
fi

"$bin/cant" --version
echo "$bin" >> "$GITHUB_PATH"
