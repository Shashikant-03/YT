#!/bin/sh
# First deploy (and any later manual one), from the laptop: deploy/deploy.sh ubuntu@<VM IP>
# The server runs GitHub's main branch: it clones it here and later updates itself (deploy/update.sh, hourly), so
# after this the laptop isn't needed. Only secrets/ is copied from the laptop; it never goes to GitHub.
set -e
HOST="$1"
[ -n "$HOST" ] || { echo "usage: $0 ubuntu@<VM IP>"; exit 1; }
cd "$(dirname "$0")/.." || exit 1
REPO="${REPO:-$(git remote get-url origin)}"
ssh "$HOST" "command -v git >/dev/null || (sudo apt-get update -qq && sudo apt-get install -y -qq git)
  [ -d yt-autopilot/.git ] || git clone -q '$REPO' yt-autopilot
  cd yt-autopilot && git fetch -q origin main && git checkout -q main && git merge -q --ff-only origin/main
  mkdir -p secrets music && chmod 700 secrets"
rsync -az --chmod=F600 secrets/ "$HOST:yt-autopilot/secrets/"
# music/ is not copied: the server fetches its own credited songs (songs job), and copying files without their
# library.json entries would drop the CC BY credit lines.
ssh "$HOST" 'cd yt-autopilot && sh deploy/setup.sh'
