# Application review UI

Browse every **round** (one day of the pipeline = one run log `~/run_logs/<UTC instant of local midnight>.jsonl`, e.g. `2026-12-13T08-00-00Z` for Vancouver; the day follows the Timezone setting) with its counts, open any listing it
touched, and see what was applied to: the employer's job posting and its description, the exact resume PDF uploaded,
every answer on every form page, and the outcome with its debug detail. Search by company, role or location across all
rounds, leave a verdict and notes, tick **Audited**, press **Reapply** to have the next run try a listing once more, and
record jobs you **applied to by hand** so the bot never applies to them. Download the saved job page or its text.
Standard library only; nothing to install.

## Where the data comes from
The run writes it; this UI only reads it, plus the review fields and reapply requests.
- `~/run_logs/applications/<id>/` (env `JOB_APPS_RECORDS`), one folder per attempt, written by `scripts/tracking/attempt.py`:
  `meta.json`, `posting.html` + `posting.txt` (the navigator's save_posting tool), `resume.pdf` (copied from the upload the
  answers log names when the outcome is recorded). `<id>` = `<start, compact ISO>_<12 hex of sha1(url key)>`.
  - `attempt.begin_listing` (the pipeline, before the applicant runs) creates it.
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
is off), then `listing_filter.py` to filter and de-duplicate them into the pipeline's database. `listing_filter.py`
also drops rows whose source is off. Reapply requests are never dropped.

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
python3 ui/review.py settings                                   # LLM provider, role and pipeline settings (the API key is never shown)
python3 ui/review.py set-provider [--provider P] [--base-url U] [--api-key-stdin]  # the one provider (and key) all roles use
python3 ui/review.py set-role <screener|tailor|applicant|navigator|scout|decider|filler> [--model M] [--effort E]
python3 ui/review.py set-pipeline [--preferences T] [--digest-hour H] [--timezone ZONE] [--poll SOURCE=MINUTES ...]
python3 ui/review.py models                                     # the model ids the provider offers
python3 ui/review.py test-endpoint                              # list the models, then one tool call + one image per distinct role model
python3 ui/review.py pipeline | pause | resume                  # queue states and today's count; stop or start screening and applying
python3 ui/review.py questions [--all]  |  answer <id> "text"   # facts the applicant asked for; the answer goes into the profile
python3 ui/review.py agents                                       # each agent's status (running, idle, stale) and recent runs
python3 ui/review.py agent-log <role> [id] [--follow]           # print a run log (newest by default); --follow waits while it runs (plain text)
python3 ui/review.py import                                     # bring older run logs in now
python3 ui/review.py serve [--port 8765] [--host 0.0.0.0 [--open]] [--allow-host NAME]  # web UI; 0.0.0.0 = private network, --open = any address
```

## HTTP API (127.0.0.1:8765, or the machine's LAN address with `--host 0.0.0.0`)
Only private-network clients are served (loopback, 10/8, 172.16/12, 192.168/16, link-local, IPv6 ULA, 100.64/10 VPNs),
and the Host header must be an IP address, localhost, or this machine's host name (blocks DNS rebinding); others get 403, with the Host and client address it saw. To reach it by a DNS name of your own, pass `--allow-host NAME` (repeatable; `.example.lan` accepts every name under that domain, `*` any name, which gives up the DNS-rebinding guard). `--open` drops both checks, so any client and any DNS name works.
There is no login: anyone on the private network can read the applications and set verdicts or reapply requests.
- `GET /api/rounds` → `{rounds, totals}`; `GET /api/attempts[?run=&q=&status=&audited=yes|no&retried=yes|no]`; `GET /api/attempts/<id>` (an attempt that is
  one half of a retry has `tries`: both tries, first first, each `{try, id, model, status, group, reason, agent_logs, current}`; `on_retry` is true for the second)
- `POST /api/attempts/<id>` `{"verdict", "notes"}`; `POST /api/attempts/<id>/audit` `{"audited", "by", "note"}`;
  `POST|DELETE /api/attempts/<id>/reapply`; `POST /api/refresh`
- `GET /api/sources` → `[{id, name, description, enabled, changed_at}]`; `POST /api/sources/<id>` `{"enabled": true|false}`
- `GET /api/settings` → `{provider: {provider, base_url, key_set}, roles: {screener|tailor|applicant|navigator|scout|decider|filler: {model, effort}} (a helper field left unset follows the applicant's; an old answerer entry is read as the decider), helper_roles: [roles that follow the applicant when unset], retry: {model, effort, all}, pipeline: {preferences, poll, paused, context_tokens (the applicant model's context window, default 200000; it sizes the applicant's history),
  digest_hour (local), timezone}, providers, efforts, sources: [... poll_minutes]}`; `POST /api/settings` `{provider: {provider, base_url, api_key?}, roles: {<role>: {model, effort}}, retry: {model, effort, all}, pipeline: {...}}`
  (an API key is write-only: it is stored in the secrets folder and never returned); `GET /api/settings/models` → `{ok, models, error}` (the saved provider's model ids); `POST /api/settings/test` → `{endpoint: {ok, models_count, error}, roles: {<role>: {model, tool_calling, image_input, error}}}` (each distinct model probed once)
- `GET /api/pipeline` → queue counts per state, the listings in flight and done today, last read per source, open question count;
  `POST /api/pipeline/pause`, `POST /api/pipeline/resume`
- `GET /api/agents` → `{running, roles: {screener|tailor|applicant: {status: running|idle|stale, since, listing, elapsed, log, last_end, last_ok,
  last, runs: [newest 50: {id, start, listing, model, state, seconds, result}]}}}`; `GET /api/agents/<role>/<log id>[?after=N]` → `{events, next, done}` (poll with
  `after=next`); `GET /api/agents/pipeline-log[?lines=200]` → `{lines}`. Log ids are checked, so nothing outside the log folder is read.
- `GET /api/questions[?all=1]`; `POST /api/questions/<id>` `{"answer"}` (adds a Q/A pair to the applicant profile and queues the listing again)
- `POST /api/attempts/<id>/manual` `{"note"}`; `POST /api/manual` `{"url", "company", "role", "location", "note"}`;
  `POST /api/lookup` `{"url"}` (job details, records nothing); `POST /api/attempts/<id>/fetch-posting` `{"url"?}`.
  The server fetches only http(s) hosts that resolve to public addresses.
- `GET /attempts/<id>/posting.html` (strict CSP: no scripts or forms; images and stylesheets load from the employer's
  site), `GET /attempts/<id>/posting.txt`, `GET /attempts/<id>/resume.pdf`; add `?download=1` to save the file
- Every POST/DELETE needs `Content-Type: application/json`, so another web page cannot send one. A browser request whose `Origin` is not this address, or whose `Sec-Fetch-Site` is not same-origin, also gets 403 (curl and scripts send neither header).

**Retries.** In Settings, the applicant card has a line "Retry failures with" (model, effort, and "retry every failure (not only model-caused)";
"(none)" turns retries off; `Test` also probes the retry model as "applicant retry"). A listing whose first try failed in a way a stronger model could fix
is tried once more on that model (README, Retries); the two tries are two attempts. Each shows a **Tries** block under its title (try number, model,
status, reason, a log link and a link to the other try), the retry's status chip reads "<STATUS> · on retry", and the list marks both with "retried".
The "retried only" checkbox (id `only-retried`, CLI `review.py list --retried yes`) shows only those. A retry waiting in the Queue dialog has a "retry" badge and the retry model.

The **Logs** button (dot while an agent runs) opens a dialog with a tab per role and a Pipeline tab: the role's status, its recent runs,
and the chosen run's transcript (model text, tool calls, collapsible results, the end summary). A run that is going refreshes every 3 s and follows
the end unless you scroll up. An attempt that has logs shows links to them under its title. Logs live in `~/run_logs/agent_logs/<role>/` (newest 300 kept per role,
secrets removed); `pipeline.log` there is rotated at 2 MB (`scripts/agent/agent_log.py`).

Web UI element ids: `logs-open`, `lg-view`, `agent-log-link`, `search`, `totals`, `sources-open` (dialog `sources-dialog`: `src-list`, a checkbox `src-<id>` and a poll-minutes box `poll-<id>` per source), `settings-open` (dialog `settings-dialog`: `role-cards`, `p-prefs`, `p-tz`, `p-digest`, `p-toggle`, `st-save`), `queue-open` (dialog `queue-dialog`), `questions-open` (dialog `questions-dialog`), `show-skipped`, `only-unaudited`, `only-retried`, `tries`, `manual-new` (dialog `manual-dialog`: `m-url`,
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
