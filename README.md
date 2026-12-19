# job-apply-agent

An AI agent that applies to jobs for you, end to end. It finds new listings, filters out ones you can't
apply to, tailors your resume, fills in and submits the application in a real browser, and logs every attempt
for review.

## How it works

A service on the VM (the pipeline, step 7) that never stops:

1. **Collects** listings from Simplify, Jobright, Discord and LinkedIn, each source on its own interval.
2. **Screens** out closed or ineligible jobs (citizenship, clearance, no sponsorship, grad-only, graduation date, your preferences) and ones already applied to: fixed rules first, then an LLM.
3. **Tailors** the resume per listing (an agent picks projects and bullets; output is a checked one-page PDF).
4. **Applies**: an agent drives a browser on a VNC desktop, runs Simplify autofill, fixes every field, submits.
5. **Records** the outcome, answers and page snapshots, and posts a daily digest to Discord. When it needs a fact it does not have, it asks you.

Each role (screener, tailor, applicant, and the applicant's helper, the answerer) uses the LLM you choose, from any provider. The applicant navigates (listing, sign-in, next page, submit, records) and sets the fields; on each form page its `decide_answers` tool has the answerer decide every answer in a fresh, small context with no browser, the applicant sets them on the page by element refs, and its `check_answers` tool (plain code) checks that the page shows what was decided. A review UI (port 8765) shows every
attempt, the queue and your open questions, sets the models and limits, and lets you re-queue a job or mark ones you
applied to by hand.

## Setup

You need:

- **A Linux VM** (Ubuntu 26.04, Python 3.14 tested) for the browser and the pipeline. Every step runs here.
- **An LLM API key** for at least one provider (or a self-hosted OpenAI-compatible endpoint).
- **Accounts**:
  - a Gmail app password for reading verification codes
  - a Simplify account to help with autofill
  - a Jobright account to apply to listings from the Jobright portal
  - a Discord account to read job postings from the northern.dev Discord server (use an alt account)
  - a Discord webhook for the daily digest and questions

### 1. Packages

```sh
sudo apt install -y openssh-server curl python3 poppler-utils xfce4 xfce4-goodies dbus-x11 \
    tigervnc-standalone-server tigervnc-tools xdotool imagemagick
wget -qO /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb && sudo apt install -y /tmp/chrome.deb
curl -LsSf https://astral.sh/uv/install.sh | sh
curl --proto '=https' --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net | sh && mv tectonic ~/.local/bin/
```

### 2. VNC desktop (display `:2`, localhost only)

```sh
vncpasswd
mkdir -p ~/.config/tigervnc && cat > ~/.config/tigervnc/xstartup <<'EOF'
#!/bin/sh
unset SESSION_MANAGER DBUS_SESSION_BUS_ADDRESS WAYLAND_DISPLAY
export XDG_SESSION_TYPE=x11 GDK_BACKEND=x11
exec dbus-launch --exit-with-session startxfce4
EOF
chmod +x ~/.config/tigervnc/xstartup
sudo tee /etc/systemd/system/vncserver.service >/dev/null <<EOF
[Unit]
Description=TigerVNC
After=network.target

[Service]
Type=forking
User=$USER
ExecStartPre=-/usr/bin/vncserver -kill :2
ExecStart=/usr/bin/vncserver :2 -localhost yes -geometry 1280x800 -depth 24
ExecStop=/usr/bin/vncserver -kill :2

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload && sudo systemctl enable --now vncserver
loginctl enable-linger $USER
```

### 3. Repo

```sh
git clone <this repo> ~/job-apps && cd ~/job-apps
cp .env.example .env
for f in secrets/*.example; do cp -n "$f" "${f%.example}"; done && chmod -R go-rwx secrets
mkdir -p data professional-portfolio ~/run_logs ~/scratch
```

Clone to `~/job-apps`; the prompts assume that path.

### 4. Agent browser

```sh
~/.local/bin/uv venv .venv --python /usr/bin/python3
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt
python3 scripts/browser_interaction/browser.py setup    # downloads Firefox
scripts/browser_interaction/start_agent_browser.sh
```

Then once, by hand over VNC:

- **Simplify**: in the agent Firefox, download Simplify and log in.
- **Jobright**: log in to the Jobright site
- **LinkedIn**: in the agent Firefox, sign in to LinkedIn. The LinkedIn source (`linkedin_parse.py`) reads listings signed out; the application subagent opens each LinkedIn job page in this browser and follows its Apply button to the employer's site, which LinkedIn shows only to a signed-in visitor. Turn the source off in the review UI while the browser is not signed in.
- **NopeCHA**: download the extension. This will handle solving CAPTCHAs
- **Discord**: run `python3 scripts/browser_interaction/chrome_cdp.py login` and sign in. This runs in chrome rather than Firefox

### 5. Your files (`professional-portfolio/`)

- `resume.tex`: resume source, with one `Expected Graduation: Mon YYYY`. Commented-out bullets/projects are alternatives the tailor can use.
- `resume.pdf`: the default resume.
- `applicant_profile.txt`: anything the resume doesn't say (address, work authorization, demographics, availability).

### 6. Secrets (`secrets/`)

Fill in the files copied in step 3; each `.example` explains its lines. Check with `python3 scripts/auth/creds.py check`.

### 7. Pipeline (the agent service)

The pipeline runs on the VM itself, as one systemd user service. It needs no other host.

```sh
sudo apt install -y xdotool imagemagick                       # the agent's screen tools
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt   # includes pydantic-ai-slim
mkdir -p ~/.config/systemd/user && cat > ~/.config/systemd/user/job-apps-pipeline.service <<'EOF'
[Unit]
Description=job-apps pipeline (collect, screen, apply)
After=network-online.target

[Service]
WorkingDirectory=%h/job-apps
Environment=PYTHONUNBUFFERED=1
ExecStart=%h/job-apps/.venv/bin/python %h/job-apps/scripts/agent/pipeline.py run
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload && systemctl --user enable --now job-apps-pipeline
```

Then, in the review UI (step 8), open **Settings**: choose the one provider all roles share
(Anthropic, OpenAI, Gemini, or any OpenAI-compatible endpoint such as vLLM or Ollama through its base URL) and its API key,
save, then pick the model and effort of each role (screener, tailor, applicant, answerer; the answerer follows the applicant until you change it) from the dropdowns (filled from the endpoint's model list), and press **Test** on the provider card (it lists the models, then runs one tool call and one image per model: the applicant needs both). Write your
preferences (what the screener should avoid), your timezone and the digest hour (local time). The pipeline starts working at once;
**Pause** stops screening and applying (sources keep being read).

**Retries:** under the applicant, "Retry failures with" takes a stronger model and effort ("(none)" turns retries off). When an
application FAILS for a reason a stronger model could fix (the agent crashed, timed out or ran out of requests, or it reports that
its own handling of the form was the cause), the listing is queued once more, ahead of ordinary listings, and the applicant runs
again on the retry model, reusing the tailored resume and told what the first try did. A listing is retried at most once, and never
after UNCONFIRMED (it may already be submitted), BLOCKED, INELIGIBLE, or a FAILED caused by the site or account (sign-in rejected,
CAPTCHA, no verification code). "Retry every failure" also retries those site-caused FAILED results. The two tries are separate
attempts in the UI, linked by a Tries block, and the digest says "Retries: N, rescued M".

`python3 scripts/agent/pipeline.py status` shows the queue from a terminal; `journalctl --user -u job-apps-pipeline -f`
follows the service. To see what each model is doing, open **Logs** in the UI: one live transcript per run (its text, tool calls and
results; keys, codes and links removed) in `~/run_logs/agent_logs/<role>/`, plus the service's own lines in `agent_logs/pipeline.log`
(`review.py agents`, `review.py agent-log ROLE --follow`). `pipeline.py screen-one URL --dry-run` and `apply-one URL` try one listing by hand.

What it does: each source is read on its own interval (Settings), new listings are screened (the fixed rules, then the
screener model), and queued listings are applied to one at a time (tailor, then applicant). It sends one Discord digest a
day (a day is one round in the UI) and a message when it needs a fact from you (answer it in the UI's **Questions**; the
answer goes into `applicant_profile.txt` and the listing is tried again) or when something blocks the whole run (a bad API
key, the browser will not start). The API key is stored in the secrets folder (`llm_keys.env`, as `LLM_API_KEY`).

### 8. Review UI

```sh
mkdir -p ~/.config/systemd/user && cat > ~/.config/systemd/user/job-apps-ui.service <<'EOF'
[Unit]
Description=job-apps review UI
After=network-online.target

[Service]
WorkingDirectory=%h/job-apps
ExecStart=/usr/bin/python3 %h/job-apps/ui/review.py serve --port 8765 --host 0.0.0.0 --allow-host *
Restart=on-failure

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload && systemctl --user enable --now job-apps-ui
```

Open `http://<vm>:8765` (no login; keep it on a private network).

## Moving from Hermes

Prompt files, side by side. Hermes (the old setup) reads `prompts/parent_prompt.md`, `prompts/application_prompt.md` and
`prompts/resume_tailor_prompt.md`; they are kept as they were. The pipeline reads `prompts/navigator_prompt.md`,
`prompts/pipeline_tailor_prompt.md`, `prompts/answerer_prompt.md` and `prompts/screener_prompt.md`. Plain `cdp_dom.py`
prints the old Hermes report; `cdp_dom.py --refs` prints the one with refs that the pipeline uses.

For an existing install that ran on Hermes Agent. Run these steps on the VM, in this order.

1. **Save the Hermes skills before you remove Hermes.** The skills `vm-desktop-control` and `job-portal-applications`
   exist only in the Hermes container. Copy them out and merge the rules that still apply into
   `prompts/navigator_prompt.md` (site quirks go in `UI_EDGE_CASES.md`). Then remove their entry from `KNOWN_ISSUES.md`.
2. **Disable the Hermes cron job, but keep it.** Two runners must never apply at the same time, since they share one
   browser. Keep the job until the pipeline has run a full day cleanly.
3. **Install the new dependencies** (from step 7):
   ```sh
   sudo apt install -y xdotool imagemagick
   ~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt
   ```
4. **Restart the review UI** so it shows the Settings, Queue and Questions dialogs:
   ```sh
   systemctl --user restart job-apps-ui && curl -s localhost:8765/api/rounds | head -c 200
   ```
5. **Pause the pipeline, then set up the models.** Run `python3 scripts/agent/pipeline.py pause`, so it starts paused.
   Then, in the UI's **Settings**, set the provider and API key, save, pick each role's model (dropdown) and effort, and press **Test** on the provider card.
   The applicant needs both tool calling and image input. Optionally pick a stronger retry model under the applicant (see Retries below; its answerer uses it too). "Applicant context (tokens)" (default 200000) is how much of its own conversation the applicant keeps before older steps are summarized; the answerer starts fresh on every page and keeps less. Also write your preferences, your timezone and the digest hour (local time).
6. **Try one listing by hand,** watching over VNC:
   ```sh
   python3 scripts/agent/pipeline.py screen-one <listing URL> --dry-run   # screen it, record nothing
   python3 scripts/agent/pipeline.py apply-one <listing URL>              # tailor and apply
   ```
   Check the attempt in the UI: the posting, the resume uploaded, the answers and the outcome.
7. **Install the service** (the unit file in step 7). It stays paused, so check that the **Queue** dialog fills from the
   sources. Then resume it with **Resume** in the UI or `pipeline.py resume`. Follow it with
   `journalctl --user -u job-apps-pipeline -f`.
8. **Check that the digest works:** `python3 scripts/agent/pipeline.py digest` sends today's summary to Discord.
9. **After one clean day,** delete the Hermes cron job and shut down the Hermes container.

These were only tested on Windows with fake models, so check them on the VM:
- the screen tools (`xdotool`, `import`)
- real provider calls: whether each endpoint accepts the effort setting and the screenshots
- `scripts/resume/resume_tailor_selftest.py`, which crashed on the Windows console before it finished

## Tests

```sh
for t in scripts/*/*_selftest.py ui/selftest.py; do python3 "$t" || echo "FAILED: $t"; done
```
