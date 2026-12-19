#!/usr/bin/env bash
# Refresh requirements.lock: the exact, checksummed versions of every Python package.
#
#   bash tools/relock.sh            newest versions allowed by requirements.txt
#
# Run it when a package needs a security update (the weekly check on GitHub says so) or after
# editing requirements.txt. Then run the checks (see README, "For developers") and commit the file.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v uv >/dev/null 2>&1 || { echo "uv is needed for this: https://docs.astral.sh/uv/ (pipx install uv)"; exit 1; }
uv pip compile requirements.txt --universal --generate-hashes --python-version 3.11 --no-header --upgrade -o requirements.lock -q
echo "requirements.lock now pins $(grep -c '^[A-Za-z]' requirements.lock) packages. Install them with: bash deploy/packages.sh"
