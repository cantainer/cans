#!/usr/bin/env bash
# TEMPORARY (PR #20): where the can's extra load time on amd64 comes from. Run after test.py,
# with XDG_DATA_HOME holding the installed can and $1 the can. Removed before merging.
set -u
can=$1
r=$(ls -d "$XDG_DATA_HOME"/cantainer/cans/*/root | head -1)
M=$r/opt/can/qwen3-0.6b/models/Qwen3-0.6B-Q8_0.gguf
L=$r/opt/can/qwen3-0.6b/llama-b13171
arch=$(uname -m)
lib=$r/usr/lib/$arch-linux-gnu
ld=$(ls "$r"/lib*/ld-linux*.so.* | head -1)
w=$(mktemp -d)
url=$(python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["lock"]["source"][sys.argv[2]]["url"])' \
  recipes/qwen3-0.6b/Canfile "$( [ "$arch" = x86_64 ] && echo amd64 || echo arm64 )")
curl -fsSL "$url" | tar -xz -C "$w"
X=$(ls -d "$w"/llama-*)
host_ld=$(readlink -f "$(readelf -l "$X/llama-completion" | sed -n 's/.*interpreter: \(.*\)]/\1/p')")
cat > "$w/native.toml" <<EOF
manifest_version = 1
name = "llama-native"
version = "0"
[entrypoint]
path = "$X/llama-completion"
args = ["-m", "$M", "-no-cnv", "--no-display-prompt"]
[args.options]
"-p" = "value"
"-n" = "value"
"-t" = "value"
[capabilities]
network = false
fs.ro = ["$X", "$M"]
EOF
args=(-p hi -n 1 -t 4)
t() { grep "load time" "$w/e" | sed -E 's/.*= +([0-9.]+) ms.*/\1/'; }
for i in 1 2 3 4; do
  "$X/llama-completion" -m "$M" -no-cnv --no-display-prompt "${args[@]}" 2>"$w/e" >/dev/null; a=$(t)
  cant run "$can" "${args[@]}" 2>"$w/e" >/dev/null; b=$(t)
  cant run "$w/native.toml" "${args[@]}" 2>"$w/e" >/dev/null; c=$(t)
  sudo unshare -m sh -c "mount --make-rprivate / && mount --bind /dev/null /etc/ld.so.cache && mount --bind $ld $host_ld && LD_LIBRARY_PATH=$L:$lib exec $L/llama-completion -m $M -no-cnv --no-display-prompt ${args[*]}" 2>"$w/e" >/dev/null; d=$(t)
  echo "diag load ms: native $a | can $b | native in cant $c | can files, no sandbox (root) $d"
done
grep -E "system_info" "$w/e" | cut -c1-300
