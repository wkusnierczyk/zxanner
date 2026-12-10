#!/bin/sh
# Installs or upgrades zxanner for the current user on Linux, without a container.
#
#   deploy/install.sh <directory with the release's wheels> [sane]
#
# It installs the `zx` command with uv, puts the systemd unit in place and starts the service. Scans stay
# where they are (~/.local/share/zxanner). Running it again upgrades.
set -eu

[ $# -ge 1 ] && [ -d "$1" ] || { echo "usage: $0 <directory with the release's wheels> [sane]" >&2; exit 2; }
wheels=$(cd "$1" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
command -v uv >/dev/null || { echo "uv is needed: https://docs.astral.sh/uv/" >&2; exit 1; }
wheel=$(find "$wheels" -name 'zxanner_cli-*.whl' | sort -V | tail -n 1)
[ -n "$wheel" ] || { echo "no zxanner_cli wheel in $wheels" >&2; exit 1; }
if [ -f "$wheels/SHA256SUMS" ]; then (cd "$wheels" && sha256sum --check --quiet SHA256SUMS); fi

# Each package of ours is named by its file. By name alone uv would also look on PyPI, where anyone could put
# a higher version of it. `--reinstall-package` keeps a cached older build of the same version from being taken.
version=${wheel##*/zxanner_cli-}
version=${version%%-*}
packages="core device escl service"
# The SANE backend, for USB and older scanners, is installed when asked for and kept from then on.
installed=$(uv tool dir 2>/dev/null)/zxanner-cli/bin/python
if [ "${2:-}" = sane ] || { [ -x "$installed" ] && "$installed" -c 'import zxanner_sane' 2>/dev/null; }; then
  packages="$packages sane"
fi
set -- --reinstall-package zxanner-cli
for package in $packages; do
  file=$(find "$wheels" -name "zxanner_$package-$version-*.whl")
  [ -n "$file" ] || { echo "no zxanner_$package wheel of version $version in $wheels" >&2; exit 1; }
  set -- "$@" --with "$file" --reinstall-package "zxanner-$package"
done
uv tool install --force --python 3.12 "$@" "$wheel"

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
