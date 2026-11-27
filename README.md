# job-apps

An AI agent that applies to internships for one applicant. Each run, a parent agent reads new listings (Simplify's
internship repo, Jobright, a Discord job server), screens them, and for each listing starts a resume-tailoring
subagent and then an application subagent. The subagents drive a real, fingerprint-patched Firefox on a VNC desktop
through the scripts in `scripts/`, fill and submit the application, and record the outcome. A small web UI shows
every attempt for review.

```
host (agent runtime)                         VM (this repo)
  Hermes Agent, hourly cron ── vm_ssh MCP ──▶  scripts/…  ─▶ browser daemon ─▶ Firefox on VNC :2 (invisible-playwright)
    parent prompt, subagents ─ vm_screen MCP ▶ VNC desktop           Chrome (headless) reads Discord
                                               data/, ~/run_logs/ ─▶ review UI on :8765
```

`AGENTS.md` describes the design in more detail; `KNOWN_ISSUES.md` and `UI_EDGE_CASES.md` track problems.

## Layout

| Path | What |
|---|---|
| `prompts/` | What the agents are told: `hermes_cron_prompt.md` (the cron job's message), `parent_prompt.md` (the run), `resume_tailor_prompt.md` and `application_prompt.md` (the two subagents) |
| `scripts/config.py` | Every path and setting, read from `.env`; also puts the script folders on the import path |
| `scripts/browser_interaction/` | The browser daemon (`browser.py`), clicking/typing (`cdp_act.py`), page inspection (`cdp_dom.py`), Simplify autofill, page capture, the Discord Chrome (`chrome_cdp.py`), `diagnose.py`, `start_agent_browser.sh` |
| `scripts/auth/` | Per-site portal passwords (`creds.py`), email codes and links from Gmail (`gmail_otp.py`) |
| `scripts/job_sources/` | Listing parsers (Simplify README and issues, Jobright, Discord), `build_queue.py`, `screen_queue.py` (eligibility screen), `prescreen.py` |
| `scripts/resume/` | Reads the applicant's files (`portfolio.py`), tailors and compiles a one-page resume (`resume_tailor.py`, `resume_variant.py`, `check_resume.py`) |
| `scripts/tracking/` | Outcome records (`record.py`), attempt folders, answers log, metrics, per-listing time budget, reapply and applied-by-hand entries |
| `ui/` | The review UI (`ui/README.md`) |
| `data/` | Records and queues the run keeps (gitignored) |
| `secrets/` | Credentials (gitignored) |
| `professional-portfolio/` | The applicant's resume and profile (gitignored) |

Every script runs as `python3 scripts/<folder>/<name>.py` with the system Python; it finds the venv by itself.
`python3 scripts/<folder>/<name>.py -h` (or the docstring at the top of the file) explains it.

## Setup

### 1. The machine

A Linux VM (tested on Ubuntu 26.04, Python 3.14) that the agent host reaches over SSH. Everything below runs on
the VM as the user the agents will log in as.

Packages: SSH server, an XFCE desktop served by TigerVNC, Chrome (only for reading Discord), `poppler-utils`
(`pdfinfo`, `pdftotext`, to check the resume is one page), and uv and tectonic (the LaTeX engine for the resume;
`latexmk` or `pdflatex` also work):

```sh
sudo apt install -y openssh-server curl python3 poppler-utils xfce4 xfce4-goodies dbus-x11 \
    tigervnc-standalone-server tigervnc-tools
wget -qO /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && sudo apt install -y /tmp/chrome.deb
curl -LsSf https://astral.sh/uv/install.sh | sh                        # -> ~/.local/bin/uv
curl --proto '=https' --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net | sh && mv tectonic ~/.local/bin/
```

The VNC desktop: display `:2`, 1280x800, reachable only from the VM itself (the VNC MCP comes in over an SSH
tunnel), started at boot:

```sh
vncpasswd                                                             # writes ~/.config/tigervnc/passwd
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
ss -ltn | grep 5902                                                   # 127.0.0.1:5902 = display :2 is up
loginctl enable-linger $USER                                          # user services (the review UI) start at boot
```

A different display or size: change the unit and set `JOB_APPS_DISPLAY` / `JOB_APPS_SCREEN` in `.env`.

SSH access for the agent host: add the host's public key, and check that a key login works from the host
(`ssh <user>@<vm> true`):

```sh
mkdir -p ~/.ssh && chmod 700 ~/.ssh
echo "<the agent host's public key>" >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
```

### 2. The repo and its settings

```sh
git clone <this repo> ~/job-apps && cd ~/job-apps
cp .env.example .env          # then edit what differs on this machine; `python3 scripts/config.py` shows the result
for f in secrets/*.example; do cp -n "$f" "${f%.example}"; done && chmod -R go-rwx secrets   # then fill in the real values (step 5)
mkdir -p data professional-portfolio ~/run_logs ~/scratch
```

`.env` only needs the VNC display if yours is not `:2`. The prompts name files as `~/job-apps/...`, `~/scratch/...`
and `~/run_logs/...`; if you clone elsewhere, search and replace `~/job-apps` in `prompts/`.

### 3. invisible-playwright and the agent browser

The agent browser is a Firefox build patched so that its fingerprint is set inside the engine, driven through
[invisible-playwright](https://github.com/oss-invisible/playwright) (Playwright's Python API). Only
`scripts/browser_interaction/browser.py` imports it.

```sh
~/.local/bin/uv venv .venv --python /usr/bin/python3
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt
python3 scripts/browser_interaction/browser.py setup   # downloads the Firefox engine (~260 MB, ~/.cache/invisible-playwright)
                                                       # and puts the Simplify add-on into the profile (~/firefox-agent)
scripts/browser_interaction/start_agent_browser.sh     # starts the daemon + Firefox on the VNC display; safe to repeat
```

Then once, by hand over VNC:

- In the agent Firefox: accept the Simplify add-on's privacy prompt, sign in to Simplify, and fill in its profile
  (the agents use Simplify's autofill first, then fix every field).
- Discord (optional source): `python3 scripts/browser_interaction/chrome_cdp.py login`, sign in to Discord in the
  Chrome window that opens, close it. `chrome_cdp.py status` says whether the profile is signed in. List the
  channels to read in `data/discord_channels.txt`: one channel URL per line (right-click the channel > Copy Link),
  then a name; the server comes from the URLs, and other intern/entry SWE channels in its sidebar are found too.

`python3 scripts/browser_interaction/browser.py status|stop|restart` controls the daemon (log in `~/.cache/job-apps/`).
Edits to command scripts are picked up without a restart; an edit to `browser.py` needs `restart`, which closes the
open tabs (sign-ins stay).

### 4. The applicant's files (`professional-portfolio/`)

- `resume.tex`: the only resume source. It must hold exactly one `Expected Graduation: Mon YYYY`. Alternative bullets
  and projects can sit in it commented out; the tailoring subagent may switch them on.
- `resume.pdf`: the compiled resume, uploaded when no tailored one is used.
- `applicant_profile.txt`: plain text the agents read for facts the resume does not show (address, work
  authorization, demographic answers, availability, owner decisions).
- A transcript PDF (optional), only uploaded where a form requires one.

`python3 scripts/resume/portfolio.py` prints the paths and whether each file exists.

### 5. Secrets (`secrets/`, mode 700, never committed)

Copied from the `secrets/*.example` samples in step 2 (the only files in `secrets/` that git tracks); each
sample explains its lines.

| File | Contents |
|---|---|
| `jobs.env` | `JOB_EMAIL=` the email used on job portals, `JOB_PASSWORD=` the default portal password |
| `site_passwords.txt` | `host = password`, one per line, for portals whose password differs (a host also covers its subdomains) |
| `gmail.env` | `GMAIL_ADDRESS=`, `GMAIL_APP_PASSWORD=` (a Google app password; IMAP, to read verification codes) |
| `job_host.env` | `DISCORD_WEBHOOK=` where the run summary is posted; `DISCORD_BOT_TOKEN=` / `DISCORD_SOURCE_CHANNEL_IDS=` only for the bot-token Discord mode; `INTERNSCAN_WEBHOOK=` only for the optional `internscan.py` |

`python3 scripts/auth/creds.py check` validates the first two without printing a password.

### 6. The agent runtime: Hermes Agent and its MCP servers

The agents run in [Hermes Agent](https://github.com/NousResearch/hermes-agent) on a separate host (here a
machine called `ai`, where Hermes runs as root); nothing on the VM calls an LLM. The host reaches the VM two
ways, both over SSH as the VM user: a shell for every command, and a tunnel to the VNC desktop, which listens
only on the VM's `127.0.0.1:5902`.

**SSH key** (on the agent host, once):

```sh
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N ""                      # skip if the host already has a key
ssh-copy-id -i ~/.ssh/id_ed25519.pub <vm user>@<vm address>           # or append the .pub to the VM's authorized_keys (step 1)
ssh <vm user>@<vm address> 'python3 ~/job-apps/scripts/config.py'     # must print the VM's paths without a password prompt
```

**VNC tunnel**: the VNC MCP server connects to a local port that forwards to the VM's display `:2`:

```sh
ssh -N -L 5902:127.0.0.1:5902 <vm user>@<vm address>                  # keep it running (autossh, or a systemd unit)
```

Then on the host, VNC is `127.0.0.1:5902` with the password set by `vncpasswd` on the VM.

**MCP servers**: register two with Hermes. The prompts call them by these names and use these tools, so any
SSH and VNC MCP servers that provide them will do (or rename the tools in `prompts/`):

| Server name | Connects to | Tools the prompts use |
|---|---|---|
| `vm_ssh` | `<vm user>@<vm address>` with the key above | `execute_command` (every script call; each call is a fresh shell), `write_file`, `job_start` / `job_status` (long commands such as `discord_parse.py --browser`, ~40 s), upload/download |
| `vm_screen` | the tunnelled VNC at `127.0.0.1:5902` | `vnc_screenshot`, `vnc_click`, `vnc_key_press`, `vnc_type_text`, `vnc_type_multiline` (a fallback: the browser is normally driven through the scripts over `vm_ssh`) |

Check both from a Hermes chat before the first run: ask it to run `~/job-apps/scripts/browser_interaction/start_agent_browser.sh`
over `vm_ssh` (it should print `agent browser up`), then to take a `vm_screen` screenshot (it should show the
XFCE desktop with the agent Firefox).

**Hermes settings**:
- Subagents: the parent starts one tailoring and one application subagent per listing with `delegate_task`.
  Give it a high turn limit: `hermes config set agent.max_turns 250`.
- The parent prompt asks to load the skills `vm-desktop-control` and `job-portal-applications`. They are not
  part of this repo; if your Hermes has no such skills, delete that sentence from the top of
  `prompts/parent_prompt.md`.
- An hourly cron job whose message is the text of `prompts/hermes_cron_prompt.md`. It only tells the agent to
  read `prompts/parent_prompt.md` on the VM over `vm_ssh` and follow it, so prompt edits take effect on the next
  run without touching the host. If the repo is not at `~/job-apps` on the VM, fix the path in that message.

Any agent runtime with equivalent tools (shell over SSH, VNC, subagents, a scheduler) works; adjust the tool
names in `prompts/`.

### 7. The review UI

Standard library only. Run it by hand:

```sh
python3 ui/review.py serve                          # http://127.0.0.1:8765
python3 ui/review.py serve --host 0.0.0.0           # reachable from the private network (no login!)
```

Or as a systemd user service that starts at boot (`loginctl enable-linger $USER` once):

```ini
# ~/.config/systemd/user/job-apps-ui.service
[Unit]
Description=job-apps review UI
After=network-online.target

[Service]
WorkingDirectory=%h/job-apps
ExecStart=/usr/bin/python3 %h/job-apps/ui/review.py serve --port 8765 --host 0.0.0.0 --allow-host *
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload && systemctl --user enable --now job-apps-ui
curl -s localhost:8765/api/rounds                   # answers when it is up
```

After a code change under `ui/` (or a script it imports): `systemctl --user restart job-apps-ui`. See
`ui/README.md` for what it shows, its CLI and its access rules.

## Tests

The `*_selftest.py` files next to the modules, and `ui/selftest.py`:

```sh
for t in scripts/*/*_selftest.py ui/selftest.py; do python3 "$t" || echo "FAILED: $t"; done
```

The browser tests start a throwaway headless Firefox of their own, so they are safe while a run is going.
`resume_tailor_selftest.py` reads the real `resume.tex` and expects its content, so it only passes with the
owner's resume.
