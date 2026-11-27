# Known issues: internship auto-apply

Written 2026-11-13 (UTC). Only open items are listed. "Unverified" means nobody has confirmed it.
No secrets are in this file.

State when written: subagents job `1f3a651785fa` PAUSED, original job `23e623383275` PAUSED.
Only one application has gone through so far: Rivian/VW, Summer 2027 (2026-11-13).

## A. Failures in the last runs (cause not found)

1. **Aptiv (Workday), dropdown questions.** Sign-in and the first two steps worked, then the 10-minute limit ran out on the dropdown questions. Which question stalled is unknown. Workday dropdowns are not native selects (click, then click an option). Nothing submitted. Listing: https://jobright.ai/jobs/info/6ada81c4950ef68d5185866c
2. **Ciena (Workday), blank form after sign-in.** The apply form had no fields and no iframes. Could be slow load, a missing click or a block; not known. Listing: https://jobright.ai/jobs/info/6ada5dc254bbabbab0715512
3. **SAP (SmartRecruiters).** Failed on 2026-11-11 (iframe / "I'm interested" button). The fixes since then were never re-tested on SAP.
4. **CAPTCHA listings (Kinaxis, Garmin, Constellation).** Decided 2026-11-18: never solved by the agent. The subagent records BLOCKED with a reason starting 'CAPTCHA', and the parent sends a `MANUAL:` Discord line with the link so the owner applies by hand. Changed 2026-11-21 (owner): the subagent first waits 20 s without touching the CAPTCHA and carries on if it has cleared; only a CAPTCHA still showing is BLOCKED.
5. **Amazon (passport.amazon.jobs).** Sign-in rejected twice. The log said the default password was used, so no `amazon.jobs` entry matched. Fix (needs the owner): add `amazon.jobs = <password>` to `job-apps/scripts/secrets/site_passwords.txt`.

## A2. From the 2026-11-19 run (fixes untested on live sites)

- Custom dropdowns (NVIDIA phone type, NOV Province, Aptiv, Valeris): new `cdp_act.py dropdown` (self-tested on Workday/Oracle-style mocks only).
- Cook Medical iCIMS resume upload: `upload` now searches same-origin iframes and open shadow roots.
- Western Digital SmartRecruiters (no fields found): `find.js`/`dom.js` now read open shadow roots. Closed shadow roots are still invisible.
- Roblox Greenhouse embed: recipe added to the rules; which URL form works is unknown.
- Copart Workday create-account loop: rules now say to fill Verify New Password too. Cause not confirmed.
- Email verification (Sage, T-Mobile, ASML, ByteDance): rules now use `gmail_otp.py`. Untested on a live run; it reads `secrets/gmail.env` (login confirmed 2026-11-20).
- Still TODO in `professional-portfolio/applicant_profile.txt`: professional reference (True Rx). Amazon needs an `amazon.jobs` entry in the site password list.
- 2026-11-19: `clear_preventable.py --apply` removed 55 listings with fixable failures from `attempted_jobs.txt` so they are retried (backup: `data/attempted_jobs.txt.bak-*`).

## A4. Browser moved to a patched Firefox (invisible_playwright; 2026-11-21 UTC; mock-tested only)

- The agent browser is now the patched Firefox of invisible_playwright (owner decision), launched and held by the `scripts/browser.py` daemon with the profile `~/firefox-agent`; Chrome on 9222 is no longer used. Same commands and output. All mock selftests pass (browser 11, cdp_act 24, widgets 59, workday 10, simplify 6, creds 33, record 17, ui). Not yet seen on a live ATS run.
- **Owner, once over VNC:** accept Simplify's privacy prompt and sign in to Simplify, sign in to Discord (in the separate Chrome: `python3 scripts/chrome_cdp.py login`, profile `~/chrome-agent`, not the Firefox profile), and sign in again to any site whose session mattered (the Chrome profile's cookies were not carried over).
- **Owner decision needed:** every launch sends an anonymous launch-counter request to GitHub (the package does not let it be turned off) and looks up the machine's public IP for its geo settings; the fingerprint reports Windows Firefox 159.
- The package implements Playwright's protocol itself and has gaps (UI_EDGE_CASES.md, Agent browser section); a Playwright call not used before may fail with a message naming the missing method.
- **First run on Firefox (2026-11-21 05:05Z):** Teradata (Database Systems) and Meta FAILED and TikTok was BLOCKED because Jobright's Apply opened its own sign-up / Google sign-in: the new profile is not signed in to Jobright. Sign in to Jobright over VNC. Tenstorrent FAILED on the Greenhouse City autocomplete. The three FAILED were re-queued (backup `attempted_jobs.txt.bak-20261121T053348Z`).
- **CAPTCHA listings re-queued (2026-11-21 05:35Z, owner request)** to see whether the patched Firefox gets past them: 27 listings whose last record was a CAPTCHA BLOCKED/FAILED (Garmin x5, Rivian x2, Kinaxis x2, LCS x2, Palantir, Tektronix Eightfold, ByteDance and others; backup `attempted_jobs.txt.bak-20261121T053527Z`). Kept: Hermeus (export-control question), Serval and Crest (UNCONFIRMED, may have been sent). The CAPTCHA rule is unchanged: a CAPTCHA that still appears is BLOCKED with a MANUAL line.
- Restarting Firefox (`browser.py restart`, a crash, or a command that times out) closes every tab; sign-ins stay in the profile.

## A5. From the 2026-11-20 07:33Z run (first live run on Playwright; fixes mock-tested only)

Result: 1 APPLIED (Ralliant, Oracle), 2 UNCONFIRMED, 7 FAILED, 16 BLOCKED (10 by prescreen). Tool fixes are listed in UI_EDGE_CASES.md (upload, dropdown, Workday date boxes, Yes/No buttons, duplicate labels, `--near`, frame text and errors, Simplify). Still open:
- **Check by hand:** Lucid Motors (Embedded Software BSP) was probably NOT sent: the resume upload failed and errors inside the Greenhouse frame were never read. Netflix (Software Engineer Intern): the resume was attached, outcome unknown. Look for confirmation emails. Both are UNCONFIRMED, so they are not retried.
- **Snowflake (Ashby) page held wrong answers** when it stopped: an export-control line ("citizen of Cuba, Iran, North Korea, or Syria ... NOT a U.S. person") and "Yes, previously worked at PwC" showed as chosen, probably by Simplify. Nothing was submitted. Review these answers on any retry.
- **Re-queued 2026-11-20** (backups `attempted_jobs.txt.bak-20261120T193831Z`, `-193916Z`): BDO Canada and Vermeer by `clear_preventable.py --apply`; Snowflake and ByteDance (create-account Email) removed by hand at the owner's request, because the script skips sponsorship wording and all ByteDance listings.
- **Bombardier:** Apply now redirects to the careers homepage; an earlier run reached the form and stopped at a signature attestation. The listing is now FAILED, so `clear_preventable.py` may queue it again.
- **Heartflow was tried 4 times** (FDA question, dropdowns, then closed). `clear_preventable.py` re-queued it each time; the last record (closed) stops that.
- **Vermeer (Workday)** stopped at 6 of 10 minutes because `budget.py` defaulted to 10 while the rules say 15. The default is now 15.
- **Record keys:** three listings were recorded under a Jobright id cut short (Serval, apexanalytix, Shield). `record.py` now refuses ids that are not 24 hex characters. The old Serval and apexanalytix lines are still in `attempted_jobs.txt` under the wrong key, so those listings will be queued again.
- **Prescreen:** T-Mobile's "authorized to work in the U.S. now and in the future" wording was not caught; the pattern now covers it.
- **Owner decisions (2026-11-20):** accept arbitration agreements required to apply (Tesla); no objection to supporting U.S./allied defense work (Shield); valid driver's licence Yes (Neogen). Added to `professional-portfolio/applicant_profile.txt` and application_prompt.md. The Tesla, Shield (both keys) and Neogen records were removed so they are retried (backup `attempted_jobs.txt.bak-20261120T192423Z`).

## A6. From the 2026-11-20 19:47Z run (fixes mock-tested only)

Result: 3 APPLIED (Gastronomous, Ralliant AI, Lucid Infotainment), 7 FAILED, 41 BLOCKED. Uploads went 13 of 13 after the A5 fix. Tool fixes (Workday question dropdowns, multiselect categories, native selects, date boxes, native date input, clearing, `--nth`, Simplify re-click, link-only email detection) are in UI_EDGE_CASES.md.
- **Rule gaps closed** (application_prompt.md, ANSWERS): U.S. immigration-status questions (OPT/CPT: KLA, Relay, Tenstorrent), residence questions (AON3D Montreal, Imagine County), past-employer-type questions (BDO public accounting firm), follow-ups after a Yes/Other (Altera referrer, Shield 'Other', Insmed relative's name), and eligibility from Jobright tags (Meta was blocked on the tag 'No H1B' alone; an earlier run passed its eligibility check).
- **Owner facts added (2026-11-20):** notice period 2 weeks (STERIS); unofficial transcript `professional-portfolio/SFU_TSCRPT_U.pdf` for required transcript slots only (Tenstorrent, Voleon). Melaleuca stays BLOCKED (drug-test consent).
- **Re-queued:** 18 listings from this run (all of the above except iA, Melaleuca, CAPTCHA and eligibility blocks); backup `attempted_jobs.txt.bak-20261121T034808Z`.
- **Not fixed:** ByteDance account creation is covered by a CAPTCHA (BLOCKED, correct); iA uses ADP Workforce Now and the agent ended in the employee registration flow.
- The Lucid Infotainment APPLIED had a Simplify 'button not found' (the panel had already run); the application itself was confirmed.

## A7. Runs of 2026-11-21 01:52Z and 03:39Z

Result: 01:52Z 5 APPLIED (TAIT, Teradata, Tektronix, Danaher, Symbotic), 0 FAILED, 20 BLOCKED; 03:39Z 2 APPLIED (Ralliant, General Motors), 1 FAILED (Teradata redirect loop), 6 BLOCKED. Fixes: split code boxes, the dropdown category false alarm, `cookies --clear` for redirect loops, `record.py` refuses a `--debug-dir` that is not a folder (Palantir was recorded with the placeholder `DEBUG_DIR`; the real folder is `debug/20261121T035057Z_palantir-technologies`).
- **Wrong block:** Mesirow was BLOCKED for graduating Apr 2028 when the posting asks for May 2028. The rule now treats the same term (within two months) as meeting it.
- **Owner fact needed:** Axon asks about UK work authorization (legally authorized in the UK, sponsorship, right-to-work check); the profile only covers Canada and the US.
- **Check by hand:** General Motors' 'currently pursuing your Bachelor' question was answered while the field showed "Bachelor's" (answers file `~/run_logs/answers/20261121T000000Z_unknown.jsonl`); the application was submitted.
- Role-type filtering by subagents (Southwest Power Pool, STMicroelectronics, Brunswick, ByteDance Student Researcher recorded BLOCKED 'not a software engineering internship') follows the parent's role-type rule.

## A8. Resume and graduation date (owner decisions 2026-11-21)

- `scripts/data/resume_facts.txt` is gone: `professional-portfolio/resume.tex` is the only resume source (read directly, or as text with `scripts/portfolio.py --text`). `applicant_profile.txt` moved to `professional-portfolio/`.
- Graduation: default **Apr 2028**, any of Dec 2027, Apr 2028, Aug 2028, Dec 2028, Apr 2029 when a posting needs it (profile 'Graduation range'). `scripts/resume_variant.py pick` chooses the date; the same date goes in every field and on the uploaded resume copy (`professional-portfolio/variants/<YYYY-MM>/resume.pdf`, only the date line changed). Earlier runs used Apr 2028 from `~/Documents/resume.pdf` (Nov 3), while `resume.tex` says Dec 2027.
- Copies are built with tectonic 0.17.0 (`~/.local/bin/tectonic`, installed 2026-11-21; XeTeX, so the copies comment out the two pdfTeX-only unicode lines). All 5 built, one page, 98.9% fill; text identical to the master except the date. After editing `resume.tex`, run `resume_variant.py build` (a copy older than resume.tex counts as missing).
- `~/Documents/resume.pdf` (Nov 3, Apr 2028) is stale and no longer used; Simplify's stored resume may be stale too, so the agent uploads the picked copy.
- Re-queued 7 graduation blocks the range now meets (GCM Grosvenor, Tesla, Palantir, Qualcomm, Cadence x2, ServiceNow); backup `attempted_jobs.txt.bak-20261121T043234Z`. Blocks the range still cannot meet (graduate by 2026 or Spring 2027, Master's only, completed degree, class standing, U.S. school) stay.
- Axon re-queued with the new 'other countries: not authorized' profile line.

## A9. Missing-info blocks, 2026-11-20 to 11-25 (reviewed 2026-11-25)

- **Owner facts added** to `applicant_profile.txt` (SAT/ACT never taken, 4-month internships, 0 co-op terms left, GPA 87%, family government employment No, denied facility access No, basic requirements Yes, AI/biometric consent Yes, drug-test consent Yes) and two rule fixes in application_prompt.md ('Other, please specify' and referral follow-ups). See UI_EDGE_CASES.md.
- **Re-queued 2026-11-25** (reapply.py, 14): SpaceX x2, Etched, Tesla (steering chassis), Thales, Ciena (embedded co-op), apexanalytix, Ameren, ServiceNow, SharkNinja, SharkNinja France, Altera (Toronto), Palantir (Year at Palantir), Snowflake (database). Their BLOCKED attempts are audited; the open ones below are not.
- **Still open, owner decisions:** Melaleuca (tobacco use, prior termination, supervisor and pay history, school-work impact); Mesirow (MSRB political-contribution questions); Insmed ('able to commute 5 days a week' to Bridgewater NJ); SAP iXp (SAP Program Code; required 'former SAP user ID'); Vivacity (US ZIP and County on a U.S.-only address form); Lifeway (church and ministry questions; probably leave); Copart (required online assessment); True Rx (professional reference, still TODO).
- **Cover letter files:** owner wants it as a future item, see FUTURE_WORK.md.

## B. Things to check by hand

6. **Rivian/VW application was submitted.** Nobody reviewed the answers it gave. Check the confirmation email.
7. **Ciena account.** The run notes conflict on whether a Workday account was created. Check email for a Workday confirmation.
8. **Workday email verification.** A new Workday account may need an email the run cannot read. The rules say to mark BLOCKED. Not seen on a real run yet.

## C. Untested changes (made 2026-11-13)

9. **Workday popup/label/honeypot fix** (`find.js`, `dom.js`). Passes the test page (7 of 7). On the real Aptiv run, sign-in worked, so it helped. It has not been run beyond that.
10. **Record tool `record.py`** (14 of 14 self-tests). Subagents and the parent use it. The Workday test wrote one line per listing with no duplicates. Not tested over a full uncapped run.
11. **VM-only rule and low-risk-questions rule** (rules file). The low-risk rule worked on Rivian/VW. Not tested on other forms.
12. **Per-site passwords** (`creds.py`). 32 of 32 self-tests. The Workday entry was used on both Workday listings. Other entries are untested.

## D. Stray state

13. (obsolete: Chrome is no longer used since 2026-11-21.)
14. `current_run.marker` from 2026-11-11 was left over (the run saw it was stale).
15. (obsolete: Chrome is no longer used since 2026-11-21.)
16. `job-apps/scripts/data/` has an empty allowlist and duplicate hyphenated copies of some files.

## E. Security / cleanup (needs the owner)

17. **Discord webhook URL was stored in plain text in the old `jobs.json` prompt**, and is in the `jobs.json.bak-*` files in `/opt/data/cron/`. Rotating the webhook is recommended.
18. `/home/hermes/job-apps/backups/pre-secrets-20261113T170956Z/` holds a second copy of the secrets. Delete it when no longer needed.
19. The VM had memory trouble (1.6 GB, now 7.4 GB). Swap and stopping Nextcloud were suggested to the owner; whether it was done is unconfirmed.

## F. Open decisions

20. **Simplify extension.** Installed in the agent profile (Simplify Copilot 3.1.14). Since 2026-11-18 the subagent runs `scripts/simplify_autofill.py` on every form page before filling anything itself, then audits and overrides work authorization, salary, EEO, start date and referral answers. Untested on a live run: whether the panel shows up and signs in on each ATS.
21. **Original job `23e623383275`** still uses the old file paths. It will not work until updated. Left paused and unmodified on purpose.
22. **Cron delivery.** Final reports go to local output only. Discord gets one message per listing from the run itself.

## G. Unverified (suspicions, not facts)

- `simplify_parse.py`: continuation rows and the closed / no-sponsorship / us-citizenship flags were never checked on live data.
- Tesla "no Apply button" failure: scrolling was the guess; never confirmed.
- `agent.max_turns 250` was set with `hermes config set`; the result was not seen, and it is not proven that cron uses it.
- That Haiku gives up too easily after tool timeouts: inferred, not shown.

## Where to look

- Run outputs (host): `/opt/data/cron/output/1f3a651785fa/`
- Run logs (VM): `/home/hermes/run_logs/`
- Records (VM): `/home/hermes/job-apps/scripts/data/attempted_jobs.txt`, `applied_jobs.txt`
- Rules the subagents follow: `/home/hermes/job-apps/prompts/application_prompt.md`

---
# Run of 2026-11-18 (job 1f3a651785fa, uncapped, 129 API calls, 83 min)

The run says: 52 listings queued, 1 new application, 37 blocked, 11 failed, 2 skipped by the one-listing-per-company cap.
The records say: 2 APPLIED, 38 BLOCKED, 11 FAILED (the counts differ slightly from the report; see 25).
Applied: Lean TECHniques (Software Intern - Hybrid); Rakuten International (Intern - Software Engineer, AI User Experience).
The job is PAUSED again.

## H. New problems from this run

23. **A subagent (Assurant) reported a password was echoed into tool output.** Not verified. I searched the run log and the two record files for the default password and both site entries and found none. I did NOT search the subagent transcripts, the host cron output file, or the Discord channel. Treat the password used on that site as possibly exposed and rotate it. Which tool call echoed it is unknown.
24. **Sign-in rejected on 7 sites:** ByteDance, General Atomics, IBM (IBMid), State Street, Nelnet, Sallie Mae, HCSC. None were retried (correct). Only two site entries exist in `site_passwords.txt` (one is `myworkdayjobs.com`), so most of these used the default password. Each needs its own entry, or an account created by hand.
25. **Counts do not match.** The report says 1 new application and calls Rakuten "already applied", but `applied_jobs.txt` has Rakuten as an application with no note. Rakuten's record may be wrong. Check the Rakuten account or email.
26. **Discord links are unverified.** The parent says several per-listing links were built from subagent output and not checked against each subagent's apply page URL. The Lean TECHniques link is one. Check against `/home/hermes/run_logs/cron_run_20261118T0656Z.jsonl`.
27. **Workday failures:** Marvell (dropdown timeout, same as Aptiv) and Assurant (popup did not submit). The Workday dropdown problem (item 1) is now seen on 2 sites.
28. **Other failures:** ZOVU (no form fields, same as Ciena in item 2); CNH (apply only on LinkedIn).
29. **Parent broke the VM-only rule.** It tried to write `/home/hermes/scratch/build_run.py` with the host write tool and was refused (outside /opt/data). No harm, but the rule was not followed.
30. **38 BLOCKED is high.** Reasons given: work authorization/citizenship/clearance, degree level, closed postings, and fields the resume cannot answer (addresses, references, GPA, SSN). Not reviewed one by one. Some may be wrong blocks (see the user's earlier complaint that it works by hand).
31. **Source cap:** the Jobright US feed hit its 50-item cap, so the GitHub list filled the gap. Listings past 50 may be missed.
32. (obsolete: the browser daemon starts Firefox on the first command and again after it dies.)

## A3. From the 2026-11-20 run

- Lucid Motors x2, Sony, Vermeer, Deliveroo (Greenhouse react-select, Workday phone code): the fields were ALREADY filled by Simplify. The inspector (`dom.js`) and `cdp_act.py dropdown` read only the input's value, which is empty for react-select and Workday chips, so they reported 'not filled / did not change'. Fixed: both now read the displayed value; `dropdown` prints 'already set' and exits 0. Self-tested on a mock (widgets_selftest, 9 pass); not yet seen on the live sites.
- Deliveroo Location (City): typed text landed in the phone country search box. `type` now refuses (exit 1, nothing typed) when focus is on another element and says to press Escape / use the suggestion list.
- Clearwater 'no start date': rule now uses the soonest upcoming term instead of BLOCKED.
- Bombardier Terms dialog: added the CONSENT / TERMS DIALOGS rule (scroll the dialog to the bottom).
- Owner decisions still open: Snowflake 'government or state-owned employment' (ICBC is a BC Crown corporation: Yes or No?), Snowflake in-office/hours-per-week confirmation, Citadel GPA scale with no 4.33 option and its return-offer / competing-offer questions, IBM account exists but the password is rejected (needs a manual reset), CAPTCHAs (Veolia, Paycom x2, Match, LCS, Tektronix).
- New: `scripts/metrics.py` logs success and failure events to ~/run_logs/events.jsonl (otp, simplify, dropdown, upload, listing outcome automatically; signin, account_create, email_verify, captcha, submit by the agent). `metrics.py summary [--since HOURS]` prints rate per area; the parent prints it at the end of a run.
- Ralliant Oracle radio: `check` now verifies state, falls back (mouse, label, element.click(), set + events), handles hidden inputs with visible labels, and takes `--near "question text"` to choose among several Yes/No groups (mock-tested, widgets_selftest 11 pass; live Oracle untested).
- Two Sigma no Next button: new NO NEXT / CONTINUE BUTTON rule (wait, compare page, look under other names/iframes, fill missing required fields).
- New VERIFY BEFORE YOU FAIL rule: no FAILED for 'would not fill' without a screenshot showing the field empty or wrong.

- **Old BLOCKED records are not split (2026-11-22).** INELIGIBLE was added (posting rules the applicant out; BLOCKED now means missing info; CAPTCHA and no-email-code are FAILED). Records written before this still say BLOCKED for eligibility, CAPTCHA and email-code cases, so the UI counts them as blocked. Owner decision: leave them, or migrate by reason text.
