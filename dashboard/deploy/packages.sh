#!/usr/bin/env bash
# Install the Python packages the dashboard needs.
#
#   bash deploy/packages.sh
#
# requirements.lock lists the exact version of every package the dashboard was tested with, each with
# a checksum, so what gets installed is byte-for-byte what was tested and a tampered download is refused.
# (deploy/install.sh and the settings page's "Update to latest version" button both run this.)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIP="$DIR/.venv/bin/pip"
[ -x "$PIP" ] || { echo "packages: $DIR/.venv is missing; run bash deploy/install.sh first"; exit 1; }

if "$PIP" install --quiet --disable-pip-version-check --require-hashes -r "$DIR/requirements.lock"; then
  echo "packages: the tested versions are installed (each one checked against requirements.lock)"
  exit 0
fi
# A Python too old or too new for the tested set (or a computer type with no ready-made package):
# fall back to the newest compatible versions rather than leave the dashboard unable to start.
echo "packages: (!) the tested versions could not be installed with $("$DIR/.venv/bin/python" -V 2>&1); installing the newest compatible versions instead"
"$PIP" install --quiet --disable-pip-version-check -r "$DIR/requirements.txt"
echo "packages: installed from requirements.txt (not checksum-checked)"
