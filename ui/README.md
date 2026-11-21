# Application review UI

Browse every **round** (one parent run = one run log `~/run_logs/<ISO>.jsonl`) with its counts, open any listing it
touched, and see what was applied to: the employer's job posting and its description, the exact resume PDF uploaded,
every answer on every form page, and the outcome with its debug detail. Search by company, role or location across all
rounds, leave a verdict and notes, and press **Reapply** to have the next run try a listing once more.
Standard library only; nothing to install.

## Where the data comes from
The run writes it; this UI only reads it, plus the review fields and reapply requests.
- `~/run_logs/applications/<id>/` (env `JOB_APPS_RECORDS`), one folder per attempt, written by `scripts/attempt.py`:
  `meta.json`, `posting.html` + `posting.txt` (the agent's `attempt.py posting`), `resume.pdf` (copied from the upload the
  answers log names when the outcome is recorded). `<id>` = `<start, compact ISO>_<12 hex of sha1(url key)>`.
  - `budget.py start --listing URL --name "Company - role" --run-log FILE` creates it.
  - `record.py write` (any status but PENDING) finishes it. A listing that was never started (a prescreen skip) gets a
    folder of its own at that point.
- `~/run_logs/answers/*.jsonl`: the answers (`meta.answers_file` points to one).
- `scripts/data/reapply.jsonl`: reapply requests (`scripts/reapply.py`).
- Older run logs are imported on start and once a minute after that (`review.py import`). Their attempts have the
  status and reason, and the answers when an answers file matches. They have no posting or resume, because nothing
  kept them then.

Status groups: APPLIED, FAILED, UNCONFIRMED, BLOCKED, SKIPPED (= BLOCKED by the prescreen), IN PROGRESS, and OTHER
(old run-log statuses such as NOT_ATTEMPTED).

## Reapply
Nothing is deleted. A request makes `screen_queue.py`:
- put the listing first in the queue, even after the 24-hour window,
- ignore its records from before the request,
- skip the prescreen.

The listing's next final record uses the request up. Cancel it at any time before then.

## For an LLM: use the CLI (JSON in, JSON out, exit 1 + `{"error": ...}` on failure)
```
python3 ui/review.py rounds [--last N]                         # rounds newest first, counts per status, totals
python3 ui/review.py list [--run R] [--q TEXT] [--status S]    # attempts newest first (S: APPLIED, FAILED, ..., IN_PROGRESS)
python3 ui/review.py get <id>                                   # meta + posting_text + answers {pages, actions, outcome}
python3 ui/review.py set <id> --verdict success|failure|unreviewed --notes "why"
python3 ui/review.py reapply <id> [--note TEXT]   |   cancel-reapply <id>
python3 ui/review.py snapshot <id> [--url URL]                  # save a posting by hand: agent browser opens the URL
python3 ui/review.py snapshot <id> --html-file page.html|page.mhtml
python3 ui/review.py attach-resume <id> --file path.pdf
python3 ui/review.py import                                     # bring older run logs in now
python3 ui/review.py serve [--port 8765] [--host 0.0.0.0 [--open]] [--allow-host NAME]  # web UI; 0.0.0.0 = private network, --open = any address
```

## HTTP API (127.0.0.1:8765, or the machine's LAN address with `--host 0.0.0.0`)
Only private-network clients are served (loopback, 10/8, 172.16/12, 192.168/16, link-local, IPv6 ULA, 100.64/10 VPNs),
and the Host header must be an IP address, localhost, or this machine's host name (blocks DNS rebinding); others get 403, with the Host and client address it saw. To reach it by a DNS name of your own, pass `--allow-host NAME` (repeatable; `.example.lan` accepts every name under that domain, `*` any name, which gives up the DNS-rebinding guard). `--open` drops both checks, so any client and any DNS name works.
There is no login: anyone on the private network can read the applications and set verdicts or reapply requests.
- `GET /api/rounds` → `{rounds, totals}`; `GET /api/attempts[?run=&q=&status=]`; `GET /api/attempts/<id>`
- `POST /api/attempts/<id>` `{"verdict", "notes"}`; `POST|DELETE /api/attempts/<id>/reapply`; `POST /api/refresh`
- `GET /attempts/<id>/posting.html` (strict CSP: no scripts or forms; images and stylesheets load from the employer's
  site), `GET /attempts/<id>/resume.pdf`
- Every POST/DELETE needs `Content-Type: application/json`, so another web page cannot send one.

Web UI element ids: `search`, `totals`, `show-skipped`, `tab-desc`, `tab-posting`, `tab-resume`, `tab-answers`,
`tab-debug`, `reapply`, `cancel-reapply`, `verdict-success`, `verdict-failure`, `notes`, `save`, `posting-link`,
`apply-link`, `listing-link`.

Environment: `JOB_APPS_RECORDS`, `JOB_APPS_RUN_LOGS`, `JOB_APPS_ANSWERS`, `JOB_APPS_DATA_DIR` (shared with `scripts/`),
`JOB_APPS_UI_DATA` (the old UI's state, merged in once).
Test: `python3 ui/selftest.py`.

## Hosted on the VM
The UI runs as the systemd user service `job-apps-ui` (lingering is on, so it starts at boot without a login):
`~/.config/systemd/user/job-apps-ui.service` runs `/usr/bin/python3 ui/review.py serve --port 8765 --host 0.0.0.0 --allow-host '*'` (any DNS name, private-network clients only) and
restarts it if it crashes. Open `http://<VM LAN address>:8765` from the private network.
- After a code change: `systemctl --user restart job-apps-ui` (index.html is read on every request; Python is not).
- Status and logs: `systemctl --user status job-apps-ui`, `journalctl --user -u job-apps-ui`.
- Stop it for good: `systemctl --user disable --now job-apps-ui`.
