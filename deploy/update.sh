#!/bin/sh
# Runs on the server (autopilot-update timer, hourly). Moves to the newest commit on GitHub's main branch, but only
# one whose GitHub check passed, then re-runs setup. After the first deploy, changing code or a channel file on
# github.com is enough: no laptop needed.
set -e
cd "$(dirname "$0")/.." || exit 1
git fetch -q origin main
new=$(git rev-parse origin/main)
[ "$new" = "$(git rev-parse HEAD)" ] && exit 0
repo=$(git remote get-url origin | sed -E 's#^(git@github\.com:|https://github\.com/)##; s#\.git$##')
state=$(curl -fsS "https://api.github.com/repos/$repo/commits/$new/check-runs" | python3 -c "
import json, sys
runs = json.load(sys.stdin).get('check_runs', [])
print('ok' if runs and all(r['status'] == 'completed' and r['conclusion'] in ('success', 'skipped', 'neutral') for r in runs) else 'wait')")
if [ "$state" != ok ]; then
  echo "main is at $new but its GitHub check has not passed (yet): not updating"
  exit 0
fi
git merge -q --ff-only "$new"
sh deploy/setup.sh
.venv/bin/python -c "from autopilot import bot; bot.notify('Updated from GitHub: ' + __import__('subprocess').run(['git', 'log', '-1', '--format=%h %s'], capture_output=True, text=True).stdout.strip())"
