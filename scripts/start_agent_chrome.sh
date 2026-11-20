#!/bin/bash
# Start the agent Chrome (debugging port 9222, profile /home/hermes/chrome-agent) if it is not already up.
# Detached with setsid so it survives the SSH session that started it. Safe to run repeatedly.
# Does not touch any other Chrome instance or profile.
# Then starts the browser daemon (scripts/browser.py) while Chrome is idle, so the first command is fast.
warm() { python3 "$(dirname "$0")/cdp_act.py" tabs >/dev/null 2>&1 || true; }
if curl -s -m 3 http://127.0.0.1:9222/json/version >/dev/null 2>&1; then
  echo "agent chrome already up on 9222"
  warm
  exit 0
fi
export DISPLAY=:2
setsid nohup google-chrome --remote-debugging-port=9222 --user-data-dir=/home/hermes/chrome-agent --no-first-run --no-default-browser-check >>/home/hermes/scratch/agent_chrome.log 2>&1 < /dev/null &
disown 2>/dev/null
for i in $(seq 1 20); do
  sleep 1
  if curl -s -m 2 http://127.0.0.1:9222/json/version >/dev/null 2>&1; then
    echo "agent chrome started on 9222 after ${i}s"
    warm
    exit 0
  fi
done
echo "ERROR: agent chrome did not open port 9222 within 20s"
exit 1
