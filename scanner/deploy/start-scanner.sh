#!/bin/bash
# Starts the scanner from its own folder, using the virtual environment made in the README.
# launchd runs this at login and restarts it if it ever stops.
cd "$(dirname "$0")/.." || exit 1
mkdir -p data
# keep the Mac awake while the scanner runs (-i: no idle sleep, -s: no system sleep on power)
exec /usr/bin/caffeinate -is ./.venv/bin/python -m sentinel_scanner --config scanner.toml run \
    --record "data/recordings/{date}.jsonl.gz"
