#!/bin/sh
# From the laptop: deploy/deploy.sh ubuntu@<VM IP>
# Copies code, channels, music and secrets to the VM, then installs and (re)starts the jobs.
set -e
HOST="$1"
[ -n "$HOST" ] || { echo "usage: $0 ubuntu@<VM IP>"; exit 1; }
cd "$(dirname "$0")/.."
rsync -az --delete --exclude .venv --exclude data --exclude models --exclude bin --exclude secrets --exclude music \
  --exclude .git --exclude __pycache__ --exclude .pytest_cache ./ "$HOST:yt-autopilot/"
ssh "$HOST" 'mkdir -p yt-autopilot/secrets yt-autopilot/music && chmod 700 yt-autopilot/secrets'
rsync -az --chmod=F600 secrets/ "$HOST:yt-autopilot/secrets/"
# music/ is not copied: the server fetches its own credited songs (songs job), and copying files without their
# library.json entries would drop the CC BY credit lines.
ssh "$HOST" 'cd yt-autopilot && sh deploy/setup.sh'
