#!/bin/sh
# Runs on the Oracle VM (Ubuntu 24.04, ARM). Safe to re-run after every deploy.
set -e
cd "$(dirname "$0")/.."
sudo apt-get update -qq
sudo apt-get install -y -qq ffmpeg fonts-noto-core curl unzip rsync git
command -v uv >/dev/null || [ -x "$HOME/.local/bin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | sh
[ -x "$HOME/.deno/bin/deno" ] || curl -fsSL https://deno.land/install.sh | sh -s -- -y --no-modify-path
export PATH="$HOME/.local/bin:$HOME/.deno/bin:$PATH"
[ -d .venv ] || uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -q -r requirements.txt
sh deploy/slim.sh
sh deploy/get-models.sh >/dev/null
# Optional local AI fallback, only when secrets/env sets OLLAMA_MODEL. Ollama listens on 127.0.0.1 only.
OLLAMA_MODEL=$(sed -n 's/^OLLAMA_MODEL=//p' secrets/env 2>/dev/null | tail -1)
if [ -n "$OLLAMA_MODEL" ]; then
  command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
  ollama pull "$OLLAMA_MODEL"
fi
chmod 700 secrets && chmod 600 secrets/* 2>/dev/null || true

for f in deploy/systemd/*; do
  sed "s#@DIR@#$PWD#g; s#@USER@#$USER#g; s#@HOME@#$HOME#g" "$f" | sudo tee "/etc/systemd/system/$(basename "$f")" >/dev/null
done
sudo systemctl daemon-reload
if grep -q '^TELEGRAM_BOT_TOKEN=..*' secrets/env 2>/dev/null; then
  sudo systemctl enable --now autopilot-bot.service
  sudo systemctl restart autopilot-bot.service
else  # Telegram is optional: approvals work in the dashboard and by email
  sudo systemctl disable --now autopilot-bot.service 2>/dev/null || true
  echo "Telegram not set up: bot off (approve in the dashboard or by email)"
fi
sudo systemctl enable --now autopilot-update.timer  # hourly: newest GitHub main whose check passed
sudo systemctl enable --now autopilot-dashboard.service
sudo systemctl restart autopilot-dashboard.service
for c in channels/*.json; do
  n=$(basename "$c" .json)
  case "$n" in _*) continue ;; esac
  if python3 -c "import json,sys; sys.exit(0 if json.load(open('$c')).get('enabled', True) else 1)"; then
    for j in find run upload stats review maint comments songs; do sudo systemctl enable --now "autopilot-$j@$n.timer"; done
    echo "jobs on for $n"
  else
    for j in find run upload stats review maint comments songs; do sudo systemctl disable --now "autopilot-$j@$n.timer" 2>/dev/null || true; done
    echo "$n is disabled in its channel file"
  fi
done
[ -s music/library.json ] || .venv/bin/python -m autopilot songs || true  # first deploy: get songs now, not tomorrow
systemctl list-timers 'autopilot-*' --no-pager
.venv/bin/python -m autopilot doctor || true
