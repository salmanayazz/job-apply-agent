# Application review UI

Review every application in `scripts/data/applied_jobs.txt`: see the resume and the job page, mark it
**success** or **failure**, and leave a description. Standard library only; nothing to install.

State lives in `ui/data/apps/<id>/` (gitignored): `meta.json`, `page.html`, `resume.pdf`.
`<id>` = first 12 hex chars of sha1 of the listing URL. New applications appear automatically.

## For an LLM: use the CLI (JSON in, JSON out, exit 1 + `{"error": ...}` on failure)

```
python3 ui/review.py list [--verdict unreviewed|success|failure]
python3 ui/review.py get <id>                 # meta + page_text (job text) + resume_text
python3 ui/review.py next-unreviewed          # oldest app without a verdict, or null
python3 ui/review.py snapshot <id>            # open the job URL in agent Chrome (:9222), save styled full page
python3 ui/review.py snapshot <id> --html-file page.html|page.mhtml   # or save a file you already have
python3 ui/review.py snapshot <id> --no-navigate [--tab N]            # capture the tab as it is now
python3 ui/review.py attach-resume <id> [--file ~/Documents/resume.pdf]  # freeze the resume used
python3 ui/review.py set <id> --verdict success|failure|unreviewed --notes "why"
python3 ui/review.py serve [--port 8765]      # web UI for the human
```

### Recommended workflow
1. `list --verdict unreviewed` (or `next-unreviewed`).
2. If `has_page` is false: `snapshot <id>` (start the agent browser with `scripts/start_agent_browser.sh` first).
   If the page needs a login or shows a captcha, navigate there with `scripts/cdp_act.py`, then
   `snapshot <id> --no-navigate`.
3. If `has_resume` is false: `attach-resume <id>`.
4. `get <id>` and read `page_text` + `resume_text`; decide.
5. `set <id> --verdict ... --notes "..."`.

`meta.json` fields: `id, company, role, url, applied_at, verdict, notes, snapshot_at, resume_at, updated_at`
(`get`/`list` add `has_page`, `has_resume`).

## HTTP API (127.0.0.1:8765)
- `GET /api/apps[?verdict=V]`, `GET /api/apps/<id>`
- `POST /api/apps/<id>` body `{"verdict": "...", "notes": "..."}` (either key optional)
- `GET /apps/<id>/page.html`, `GET /apps/<id>/resume.pdf`

Web UI element ids: `verdict-success`, `verdict-failure`, `notes`, `save`, `tab-page`, `tab-resume`, `original-link`.

Environment: `JOB_APPS_DATA_DIR` (source records dir, shared with `scripts/`), `JOB_APPS_UI_DATA` (UI state dir).
Test: `python3 ui/selftest.py`.
