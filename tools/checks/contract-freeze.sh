#!/bin/sh
# Usage: contract-freeze.sh <base> <head>
# Fails when the committed contract (the API or the capability model) changed between the two commits
# and docs/DECISIONS.md did not.
set -eu
changed=$(git diff --name-only "$1" "$2")
contract=$(printf '%s\n' "$changed" | grep -E '^docs/(openapi|capabilities\.schema)\.json$' || true)
[ -n "$contract" ] || exit 0
if printf '%s\n' "$changed" | grep -qx 'docs/DECISIONS.md'; then exit 0; fi
printf >&2 'The contract changed without a recorded decision:\n%s\n' "$contract"
printf >&2 'Say what changed and why in docs/DECISIONS.md, in the same pull request.\n'
exit 1
