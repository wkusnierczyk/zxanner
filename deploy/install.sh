#!/bin/sh
# Installs or upgrades zxanner for the current user on Linux, without a container.
#
#   deploy/install.sh <directory with the release's wheels>
#
# It installs the `zx` command with uv, puts the systemd unit in place and starts the service. Scans stay
# where they are (~/.local/share/zxanner). Running it again upgrades.
set -eu

[ $# -eq 1 ] && [ -d "$1" ] || { echo "usage: $0 <directory with the release's wheels>" >&2; exit 2; }
wheels=$(cd "$1" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
command -v uv >/dev/null || { echo "uv is needed: https://docs.astral.sh/uv/" >&2; exit 1; }
wheel=$(find "$wheels" -name 'zxanner_cli-*.whl' | sort -V | tail -n 1)
[ -n "$wheel" ] || { echo "no zxanner_cli wheel in $wheels" >&2; exit 1; }
if [ -f "$wheels/SHA256SUMS" ]; then (cd "$wheels" && sha256sum --check --quiet SHA256SUMS); fi

# Only zxanner's own packages come from the directory; `--reinstall-package` keeps a cached older build
# of the same version from being taken.
uv tool install --force --python 3.12 --find-links "$wheels" \
  --reinstall-package zxanner-cli --reinstall-package zxanner-core --reinstall-package zxanner-device \
  --reinstall-package zxanner-escl --reinstall-package zxanner-service "$wheel"

command -v tesseract >/dev/null ||
  echo "note: without Tesseract there is no searchable output (apt install tesseract-ocr tesseract-ocr-pol tesseract-ocr-deu)"

if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
  mkdir -p "$units"
  cp "$here/zxanner.service" "$units/zxanner.service"
  systemctl --user daemon-reload
  systemctl --user enable zxanner.service
  systemctl --user restart zxanner.service
  echo "running: systemctl --user status zxanner"
  echo "to keep it running while you are logged out: loginctl enable-linger $(id -un)"
else
  echo "installed; no systemd user session here, so start it with: zx serve"
fi
