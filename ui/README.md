# Application review UI

Browse every **round** (one parent run = one run log `~/run_logs/<ISO>.jsonl`) with its counts, open any listing it
touched, and see what was applied to: the employer's job posting and its description, the exact resume PDF uploaded,
every answer on every form page, and the outcome with its debug detail. Search by company, role or location across all
rounds, leave a verdict and notes, tick **Audited**, press **Reapply** to have the next run try a listing once more, and
record jobs you **applied to by hand** so the bot never applies to them. Download the saved job page or its text.
Standard library only; nothing to install.

## Where the data comes from
The run writes it; this UI only reads it, plus the review fields and reapply requests.
- `~/run_logs/applications/<id>/` (env `JOB_APPS_RECORDS`), one folder per attempt, written by `scripts/tracking/attempt.py`:
  `meta.json`, `posting.html` + `posting.txt` (the agent's `attempt.py posting`), `resume.pdf` (copied from the upload the
  answers log names when the outcome is recorded). `<id>` = `<start, compact ISO>_<12 hex of sha1(url key)>`.
  - `budget.py start --listing URL --name "Company - role" --run-log FILE` creates it.
  - `record.py write` (any status but PENDING) finishes it. A listing that was never started (a prescreen skip) gets a
    folder of its own at that point.
- `~/run_logs/answers/*.jsonl`: the answers (`meta.answers_file` points to one).
- `data/reapply.jsonl`: reapply requests (`scripts/tracking/reapply.py`).
- Applied by hand: `scripts/tracking/manual.py` (see below) writes the records and an attempt folder of its own (run `manual`).
- Older run logs are imported on start and once a minute after that (`review.py import`). Their attempts have the
  status and reason, and the answers when an answers file matches. They have no posting or resume, because nothing
  kept them then.

Status groups: APPLIED, MANUAL (applied by hand; not counted in the bot's success rate), FAILED, UNCONFIRMED, BLOCKED (missing info), INELIGIBLE (the posting rules the applicant out), SKIPPED (= removed by the prescreen; older ones are BLOCKED), IN PROGRESS, and OTHER
(old run-log statuses such as NOT_ATTEMPTED).

## Reapply
Nothing is deleted. A request makes `screen_queue.py`:
- put the listing first in the queue, even after the 24-hour window,
- ignore its records from before the request,
- skip the prescreen.

The listing's next final record uses the request up. Cancel it at any time before then.

## Audited
A check per attempt: someone (the owner in the UI, `by: owner`; Claude with `review.py audit`, `by: claude`) looked at the
results and they are right, or the problem they showed has been dealt with. It keeps who, when and an optional note
(`audited_by`, `audited_at`, `audit_note`). The list shows ✓, each round shows how many are audited, and "not audited
only" hides the rest. It is separate from the verdict (Good / Bad = was the application itself right).

## Applied by hand
For a job you applied to yourself (a CAPTCHA listing the bot sent you as MANUAL, or one it never saw). Either press
**I applied by hand** on an attempt (uses its listing, keys and saved posting), or **+ Applied by hand** with the job URL
(Look up fills company, role and location from the page; fix them if needed). `scripts/tracking/manual.py` then:
- writes APPLIED to `attempted_jobs.txt` and `applied_jobs.txt` (reason "applied by hand by the owner"; no metrics event),
  so runs skip it by URL key, and `screen_queue.py` also by role key (company|title|location) when the bot finds the same
  job under another link. The Jobright link is the best URL to give: it is the URL key the bot sees.
- uses up a pending reapply request for it,
- makes an attempt (group MANUAL, round "Applied by hand", audited) with the job details: Jobright listing data, Workday's
  job JSON, the page's schema.org JobPosting data, or the page itself. Shown in the Description, Posting and Debug tabs.

## Job sources
**Sources** (top bar) turns each job source on or off for the next runs (a run already going keeps what it read).
Kept in `data/sources.json` by `scripts/job_sources/sources.py`; every source is on until turned off. The run reads its
sources only through `scripts/job_sources/collect.py`, which runs the parser of each source that is on (never one that
is off), then `build_queue.py` to filter and de-duplicate them into the queue. `build_queue.py` and `screen_queue.py`
also drop queue rows whose source is off. Reapply requests are never dropped.

## Job posting: download and fetch
The ⤓ links next to the tabs download the saved job page (`posting.html`) and its text (`posting.txt`), named after the
job. **Fetch the posting now** (shown when none was saved) and **Re-fetch** get it over HTTP with `manual.py`'s fetcher:
no agent browser, so safe during a run. Pages that only render in a browser need `review.py snapshot` (not during a run).

## For an LLM: use the CLI (JSON in, JSON out, exit 1 + `{"error": ...}` on failure)
```
python3 ui/review.py rounds [--last N]                         # rounds newest first, counts per status, totals
python3 ui/review.py list [--run R] [--q TEXT] [--status S] [--audited yes|no]   # attempts newest first (S: APPLIED, MANUAL, FAILED, ..., IN_PROGRESS)
python3 ui/review.py get <id>                                   # meta + posting_text + answers {pages, actions, outcome}
python3 ui/review.py set <id> --verdict success|failure|unreviewed --notes "why"
python3 ui/review.py audit <id> [--by claude|owner] [--note "what was checked or fixed"] [--clear]   # default --by claude
python3 ui/review.py reapply <id> [--note TEXT]   |   cancel-reapply <id>
python3 ui/review.py applied-by-hand <id> [--note T]  |  applied-by-hand --url URL [--company C --role R --location L] [--note T]
python3 ui/review.py fetch-posting <id> [--url URL]            # save the posting over HTTP (no browser)
python3 ui/review.py snapshot <id> [--url URL]                  # save a posting by hand: agent browser opens the URL
python3 ui/review.py snapshot <id> --html-file page.html|page.mhtml
python3 ui/review.py attach-resume <id> --file path.pdf
python3 ui/review.py sources                                    # the job sources, each with enabled true|false
python3 ui/review.py source <id> on|off                         # turn one on or off for the next runs
python3 ui/review.py import                                     # bring older run logs in now
python3 ui/review.py serve [--port 8765] [--host 0.0.0.0 [--open]] [--allow-host NAME]  # web UI; 0.0.0.0 = private network, --open = any address
```

## HTTP API (127.0.0.1:8765, or the machine's LAN address with `--host 0.0.0.0`)
Only private-network clients are served (loopback, 10/8, 172.16/12, 192.168/16, link-local, IPv6 ULA, 100.64/10 VPNs),
and the Host header must be an IP address, localhost, or this machine's host name (blocks DNS rebinding); others get 403, with the Host and client address it saw. To reach it by a DNS name of your own, pass `--allow-host NAME` (repeatable; `.example.lan` accepts every name under that domain, `*` any name, which gives up the DNS-rebinding guard). `--open` drops both checks, so any client and any DNS name works.
There is no login: anyone on the private network can read the applications and set verdicts or reapply requests.
- `GET /api/rounds` → `{rounds, totals}`; `GET /api/attempts[?run=&q=&status=&audited=yes|no]`; `GET /api/attempts/<id>`
- `POST /api/attempts/<id>` `{"verdict", "notes"}`; `POST /api/attempts/<id>/audit` `{"audited", "by", "note"}`;
  `POST|DELETE /api/attempts/<id>/reapply`; `POST /api/refresh`
- `GET /api/sources` → `[{id, name, description, enabled, changed_at}]`; `POST /api/sources/<id>` `{"enabled": true|false}`
- `POST /api/attempts/<id>/manual` `{"note"}`; `POST /api/manual` `{"url", "company", "role", "location", "note"}`;
  `POST /api/lookup` `{"url"}` (job details, records nothing); `POST /api/attempts/<id>/fetch-posting` `{"url"?}`.
  The server fetches only http(s) hosts that resolve to public addresses.
- `GET /attempts/<id>/posting.html` (strict CSP: no scripts or forms; images and stylesheets load from the employer's
  site), `GET /attempts/<id>/posting.txt`, `GET /attempts/<id>/resume.pdf`; add `?download=1` to save the file
- Every POST/DELETE needs `Content-Type: application/json`, so another web page cannot send one.

Web UI element ids: `search`, `totals`, `sources-open` (dialog `sources-dialog`: `src-list`, a checkbox `src-<id>` per source), `show-skipped`, `only-unaudited`, `manual-new` (dialog `manual-dialog`: `m-url`,
`m-lookup`, `m-company`, `m-role`, `m-location`, `m-note`, `m-save`), `audited`, `mark-manual`, `fetch-posting`,
`download-posting`, `download-text`, `tab-desc`, `tab-posting`, `tab-resume`, `tab-answers`,
`tab-debug`, `reapply`, `cancel-reapply`, `verdict-success`, `verdict-failure`, `notes`, `save`, `posting-link`,
`apply-link`, `listing-link`.

Environment: `JOB_APPS_RECORDS`, `JOB_APPS_RUN_LOGS`, `JOB_APPS_ANSWERS`, `JOB_APPS_DATA_DIR` (shared with `scripts/`),
`JOB_APPS_UI_DATA` (the old UI's state, merged in once).
Test: `python3 ui/selftest.py` and `python3 scripts/tracking/manual_selftest.py`.

## Hosted on the VM
The UI runs as the systemd user service `job-apps-ui` (lingering is on, so it starts at boot without a login):
`~/.config/systemd/user/job-apps-ui.service` runs `/usr/bin/python3 ui/review.py serve --port 8765 --host 0.0.0.0 --allow-host '*'` (any DNS name, private-network clients only) and
restarts it if it crashes. Open `http://<VM LAN address>:8765` from the private network.
- After a code change: `systemctl --user restart job-apps-ui` (index.html is read on every request; Python is not).
- Status and logs: `systemctl --user status job-apps-ui`, `journalctl --user -u job-apps-ui`.
- Stop it for good: `systemctl --user disable --now job-apps-ui`.
