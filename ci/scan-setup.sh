#!/usr/bin/env bash
# Sets up `cant scan` for a recipe's scanners (ci/scanners.toml) in $XDG_CONFIG_HOME: the
# definitions (scanners/), the `cans-osv` cant, and the scanner cans pulled and approved.
# Prints the scanners' names, one per line.
#
#   ci/scan-setup.sh RECIPE
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
config=${XDG_CONFIG_HOME:?set XDG_CONFIG_HOME to a fresh directory}
mkdir -p "$config/cantainer/scanners" "$config/cantainer/cants"
cp "$root"/scanners/*.toml "$root"/scanners/*.jq "$config/cantainer/scanners/"
pylib=$(python3 -I -S -c 'import os, sysconfig; print(os.path.realpath(sysconfig.get_paths()["stdlib"]))')
# python3's own libraries `cant` grants; the ones its _ssl module loads later (libssl,
# libcrypto) it can't see, so they're named here.
ssl_libs=$(ldd "$(python3 -I -S -c 'import _ssl; print(_ssl.__file__)')" \
  | awk '$2 == "=>" && $3 ~ /^\// {printf ", \"%s\"", $3}')
sed -e "s|@SCRIPT@|$root/ci/osv.py|g" -e "s|@PYLIB@|$pylib|g" -e "s|@LIBS@|$ssl_libs|g" \
  "$root/ci/cants/cans-osv.toml.in" > "$config/cantainer/cants/cans-osv.toml"
names=$(python3 -I "$root/ci/scanners.py" "$1")
for s in $names; do
  run=$(python3 -I -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["run"])' \
    "$root/scanners/$s.toml")
  # A published scanner can: pulled and approved as anyone would (a local cant needs neither).
  case $run in
    */*) cant pull --quiet "$run" >/dev/null && cant approve "$run" >/dev/null ;;
  esac
done
echo "$names"
