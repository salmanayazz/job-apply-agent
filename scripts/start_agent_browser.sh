#!/bin/bash
# Start the agent browser (the patched Firefox that scripts/browser.py's daemon runs on the VNC display :2,
# profile ~/firefox-agent) if it is not already up, and wait until it answers. Safe to run repeatedly.
# The first time it also downloads the Firefox engine and the Simplify add-on (browser.py setup).
# The daemon is detached (its own session), so it survives the SSH session that started it.
D="$(cd "$(dirname "$0")" && pwd)"
if [ ! -e "$HOME/firefox-agent/extensions/sabre@simplify.jobs.xpi" ] || ! ls -d "$HOME"/.cache/invisible-playwright/firefox-* >/dev/null 2>&1; then
  "$D/../.venv/bin/python" "$D/browser.py" setup || { echo "ERROR: browser setup failed"; exit 1; }
fi
if out=$(python3 "$D/cdp_act.py" tabs 2>&1); then
  echo "agent browser up"
  echo "$out"
  exit 0
fi
echo "$out"
echo "ERROR: the agent browser did not start; see ~/.cache/job-apps/browser-agent.log"
exit 1
