#!/bin/sh
# Puts `cant` on PATH for the rest of the job ($GITHUB_PATH).
#
# CANTAINER_REF set: build it from that cantainer commit, branch or tag (to try changes to
# `cant build` before they're released; allow lists then limit ports only). Otherwise: install
# release CANT_VERSION's .deb, checked against SHA256SUMS, whose signature must be from
# CANTAINER_KEY. The .deb loads cant's AppArmor profile, so Ubuntu lets it create the namespace
# that enforces allow lists: every networked can is tested with its hosts enforced.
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
        x86_64) arch=amd64 ;;
        aarch64) arch=arm64 ;;
        *) echo "get-cant: no cant release for $(uname -m)" >&2; exit 1 ;;
    esac
    dl="$RUNNER_TEMP/cant-dl"
    mkdir -p "$dl"
    cd "$dl"
    base="https://github.com/cantainer/cantainer/releases/download/v$CANT_VERSION"
    deb="cantainer_$CANT_VERSION-1_$arch.deb"
    for f in "$deb" SHA256SUMS SHA256SUMS.asc; do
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
    grep " $deb\$" SHA256SUMS | sha256sum -c -
    sudo apt-get install -y -qq -o Acquire::http::Timeout=30 "./$deb" >/dev/null
    ln -s /usr/bin/cant "$bin/cant"
    # The release must enforce hosts here; a can tested without that proves less than it says.
    cant check | tee check.txt
    grep -q "host allowlists are enforced" check.txt \
        || { echo "get-cant: hosts aren't enforced on this runner" >&2; exit 1; }
fi

"$bin/cant" --version
echo "$bin" >> "$GITHUB_PATH"
