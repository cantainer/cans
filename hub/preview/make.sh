#!/bin/sh
# Remakes hub/src/assets/preview.png (1200x630) from preview.html with headless Chrome.
#   hub/preview/make.sh [CHROME]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
chrome=${1:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
profile=$(mktemp -d)
"$chrome" --headless=new --disable-gpu --hide-scrollbars --allow-file-access-from-files \
  --user-data-dir="$profile" --window-size=1200,630 \
  --screenshot="$here/../src/assets/preview.png" "file://$here/preview.html"
rm -rf "$profile"
