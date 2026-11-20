# Project overview

An AI internship auto-apply tool. A parent agent (prompts/parent_prompt.md) reads internship listings (Jobright and similar), screens them with scripts/screen_queue.py, and starts one subagent per listing (prompts/child_rules.md). Each subagent drives a Chrome on a VM through CDP scripts in scripts/ (cdp_act.py clicks, types and fills; cdp_dom.py inspects the page; find.js and dom.js run inside the page), fills and submits the application, and records the outcome with scripts/record.py. Results go to scripts/data/attempted_jobs.txt and applied_jobs.txt, run logs and debug folders to ~/run_logs, success/failure counts to ~/run_logs/events.jsonl (scripts/metrics.py), and one Discord message per listing. The applicant's extra facts live in scripts/data/applicant_profile.txt. KNOWN_ISSUES.md tracks open problems and fixes; the ui/ folder is a small review UI.

Tests are the *_selftest.py scripts in scripts/ (widgets_selftest.py and workday_selftest.py open a throwaway tab in the agent Chrome; do not run them while a run is active).

# Rules

- Don't look in the secrets dir.
- Write down every UI edge case you find (odd widgets, page structures, login or email quirks, things that broke a run) in UI_EDGE_CASES.md, using its entry format and status, in the same change that fixes it. Add a line to KNOWN_ISSUES.md only for open problems and owner decisions.
