#!/bin/sh
# Usage: zero-diff.sh <base> <head> [<allowed path>...]
#
# What had to change outside the allowed paths to add a device or a backend: the design's test of its own
# device independence (phase 5). Nothing, or the abstraction leaks, and the layer is what needs fixing.
# The allowed paths are those of a backend called sane, unless given. The lockfile only follows from them.
set -eu
[ $# -ge 2 ] || { echo "usage: $0 <base> <head> [<allowed path>...]" >&2; exit 2; }
base=$1 head=$2
shift 2
[ $# -gt 0 ] || set -- packages/zxanner-sane/ devices/ fixtures/
outside=0 inside=0
list=$(git diff --name-only --no-renames "$base" "$head")
while IFS= read -r file; do
  [ -n "$file" ] || continue
  allowed=false
  [ "$file" != uv.lock ] || allowed=true
  for path in "$@"; do
    case $file in "$path"*) allowed=true ;; esac
  done
  if $allowed; then inside=$((inside + 1)); else
    outside=$((outside + 1))
    echo "outside: $file"
  fi
done <<EOF
$list
EOF
echo "$inside file(s) changed within $* and the lockfile, $outside outside"
[ "$outside" -eq 0 ]
