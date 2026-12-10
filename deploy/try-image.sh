#!/bin/sh
# Usage: try-image.sh <image>
# Runs the image as compose does, read-only and without privileges, and scans a page from a fake scanner
# into a searchable PDF/A through it.
set -eu
image=$1
here=$(cd "$(dirname "$0")/.." && pwd)
cleanup() { docker rm -f zxanner-try >/dev/null 2>&1 || true; [ -z "${fake:-}" ] || kill "$fake" 2>/dev/null || true; }
trap cleanup EXIT

command -v uv >/dev/null || pip install -q uv
(cd "$here" && uv sync -q --locked --all-packages)
"$here/.venv/bin/fake-scanner" synthetic/flatbed-adf --port 9095 --reload &
fake=$!

docker run -d --name zxanner-try --network host --read-only --tmpfs /tmp --cap-drop ALL \
  --security-opt no-new-privileges:true -v /data "$image" zx serve --host 127.0.0.1 >/dev/null
for _ in $(seq 60); do
  state=$(docker inspect -f '{{.State.Health.Status}}' zxanner-try)
  [ "$state" = healthy ] && break
  [ "$(docker inspect -f '{{.State.Running}}' zxanner-try)" = true ] || { docker logs zxanner-try; exit 1; }
  sleep 1
done
[ "$state" = healthy ] || { docker logs zxanner-try; echo "never healthy"; exit 1; }

curl -fsS http://127.0.0.1:8420/ | grep -q "<title>zxanner</title>"
[ "$(docker exec zxanner-try id -u)" != 0 ] || { echo "it runs as root"; exit 1; }
out=$(mktemp -d)
ZXANNER_API=http://127.0.0.1:8420 "$here/.venv/bin/zx" scan localhost:9095 \
  --preset receipt --name Try --export "$out" 2>&1 | tee "$out/log"
test -s "$out/Try.pdf"
if grep -E 'ocr_(unavailable|language_missing|failed)' "$out/log"; then exit 1; fi
docker stop -t 15 zxanner-try >/dev/null
[ "$(docker inspect -f '{{.State.ExitCode}}' zxanner-try)" = 0 ] || { docker logs zxanner-try; exit 1; }
echo "the image works"
