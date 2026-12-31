#!/usr/bin/env bash
# Sets up `cant scan` for a recipe's scanners (ci/scanners.toml) in $XDG_CONFIG_HOME: the
# definitions (scanners/), the `cans-osv` and `cans-omg` cants, and the scanner cans pulled and
# approved.
# Prints the scanners' names, one per line.
#
#   ci/scan-setup.sh [--skip-unbuilt] RECIPE
#
# --skip-unbuilt (the test job): a scanner can with no build for this platform yet ("has no
# build for darwin/arm64") is left out with a warning instead of failing. Only until the
# scanner cans are published with that platform: the reports job, which runs after every push,
# doesn't pass it.
set -euo pipefail
skip_unbuilt=false
if [ "${1:-}" = --skip-unbuilt ]; then skip_unbuilt=true; shift; fi
root=$(cd "$(dirname "$0")/.." && pwd)
config=${XDG_CONFIG_HOME:?set XDG_CONFIG_HOME to a fresh directory}
mkdir -p "$config/cantainer/scanners" "$config/cantainer/cants"
cp "$root"/scanners/*.toml "$root"/scanners/*.jq "$config/cantainer/scanners/"
py() { python3 -I -S -c "$@"; }
ssl_module=$(py 'import _ssl; print(_ssl.__file__)')
if [ "$(uname -s)" = Darwin ]; then
  # macOS: python3's whole prefix (stdlib, libpython, extension modules); the libraries its
  # _ssl module links outside macOS's own (Homebrew's OpenSSL), each with its real path; and
  # the CA file its OpenSSL reads, or macOS's /etc/ssl/cert.pem through SSL_CERT_FILE.
  # The interpreter by its path: `cant` looks a bare name up in a standard PATH, where macOS's
  # /usr/bin/python3 is a stub for the developer tools.
  python=$(py 'import os, sys; print(os.path.realpath(sys.executable))')
  pylib=$(py 'import os, sys; print(os.path.realpath(sys.base_prefix))')
  # A framework build (python.org's, which setup-python installs on the runners) doesn't run
  # in bin/python3.x: that program only starts Resources/Python.app/Contents/MacOS/Python, a
  # second program the cant may not execute (the prefix is read-only). Run that one directly.
  if [ -x "$pylib/Resources/Python.app/Contents/MacOS/Python" ]; then
    python=$pylib/Resources/Python.app/Contents/MacOS/Python
  fi
  # Every library python3 and its _ssl module load from outside macOS's own (/usr/lib,
  # /System): Homebrew's OpenSSL, gettext and so on, each by the path named and its real path.
  ssl_libs=$(python3 -I -S - "$python" "$ssl_module" <<'PY'
import os, subprocess, sys
seen, todo, out = set(), list(sys.argv[1:]), []
while todo:
    f = todo.pop()
    lines = subprocess.run(["otool", "-L", f], capture_output=True, text=True, check=True).stdout
    for line in lines.splitlines()[1:]:
        lib = line.split()[0]
        if not lib.startswith("/") or lib.startswith(("/usr/lib/", "/System/")) or lib in seen:
            continue
        seen.add(lib)
        real = os.path.realpath(lib)
        out += [lib, real] if real != lib else [lib]
        todo.append(real)
print("".join(f', "{p}"' for p in out))
PY
)
  cafile=$(py 'import ssl; print(ssl.get_default_verify_paths().openssl_cafile)')
  [ -f "$cafile" ] || cafile=/etc/ssl/cert.pem
  certs="\"$cafile\", \"$(py 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$cafile")\""
  env_set="SSL_CERT_FILE = \"$cafile\""
else
  pylib=$(py 'import os, sysconfig; print(os.path.realpath(sysconfig.get_paths()["stdlib"]))')
  # python3's own libraries `cant` grants; the ones its _ssl module loads later (libssl,
  # libcrypto) it can't see, so they're named here.
  ssl_libs=$(ldd "$ssl_module" | awk '$2 == "=>" && $3 ~ /^\// {printf ", \"%s\"", $3}')
  python=python3
  certs='"/etc/ssl", "/usr/lib/ssl", "/usr/share/ca-certificates"'
  env_set=""
fi
for script in osv omg; do
  sed -e "s|@PYTHON@|$python|g" -e "s|@SCRIPT@|$root/ci/$script.py|g" -e "s|@PYLIB@|$pylib|g" \
    -e "s|@LIBS@|$ssl_libs|g" -e "s|@CERTS@|$certs|g" -e "s|@ENV@|$env_set|g" \
    "$root/ci/cants/cans-$script.toml.in" > "$config/cantainer/cants/cans-$script.toml"
done
names=""
for s in $(python3 -I "$root/ci/scanners.py" "$1"); do
  run=$(python3 -I -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["run"])' \
    "$root/scanners/$s.toml")
  # A published scanner can: pulled and approved as anyone would (a local cant needs neither).
  case $run in
    */*)
      # A scanner can pushed in this same run may be seen for a moment without its
      # signature (the tag moved, the signature not yet found): tried again a few times.
      pulled=false
      for try in 1 2 3 4; do
        if out=$(cant pull --quiet "$run" 2>&1 >/dev/null); then pulled=true; break; fi
        grep -q "isn't signed" <<<"$out" && [ "$try" -lt 4 ] || break
        echo "::warning::scanner $s: $run seen unsigned; trying again in 30 s" >&2
        sleep 30
      done
      if ! $pulled; then
        if $skip_unbuilt && grep -q "has no build for" <<<"$out"; then
          echo "::warning::scanner $s skipped: $run $(grep -o 'has no build for [^ ,;)]*' <<<"$out" | head -n 1) yet" >&2
          continue
        fi
        echo "$out" >&2
        exit 1
      fi
      cant approve "$run" >/dev/null
      ;;
  esac
  names="$names $s"
done
printf '%s\n' $names
