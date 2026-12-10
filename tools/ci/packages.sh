#!/bin/sh
# Installs Ubuntu packages on a CI machine: tools/ci/packages.sh <package>...
#
# Some of GitHub's machines start without Ubuntu's own package sources. `apt-get update` is content with
# the others, so whether it worked shows only in whether the packages are known. This waits for them, and
# then adds the source itself.
set -eu

known() {
  for package in "$@"; do
    apt-cache show "$package" >/dev/null 2>&1 || return 1
  done
}

for try in 1 2 3 4; do
  sudo apt-get -o Acquire::Retries=3 update -q
  if known "$@"; then
    exec sudo apt-get -o Acquire::Retries=3 install -qy "$@"
  fi
  echo "not known yet (try $try): $*"
  ls /etc/apt/sources.list.d || true
  if [ "$try" -ge 2 ]; then
    . /etc/os-release
    echo "deb http://archive.ubuntu.com/ubuntu $VERSION_CODENAME main universe" |
      sudo tee /etc/apt/sources.list.d/ubuntu-archive.list
  else
    sleep 15
  fi
done
echo "no package source has: $*" >&2
exit 1
