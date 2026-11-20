# UI edge cases (application sites and the browser tools)

Every odd behaviour we find on an application page or in the CDP tools goes here, so the same trap is not hit twice.
Add an entry whenever a run fails, or a fix is needed, because a page behaved unexpectedly. Keep each entry short:

**Site / widget** - what the page does - what went wrong - what handles it now (script, rule, or "unsolved").

Status: `fixed` (code or rule handles it, mock-tested), `live-ok` (seen working on the real site), `open` (still fails).

## Form widgets

- **react-select (Greenhouse job-boards, Lucid, Sony, Deliveroo)** - the chosen value is shown in a sibling `singleValue` div; the `<input>` stays empty. The inspector said "not filled" and `dropdown` said "did not change", so the agent fought fields Simplify had already filled. Fix: `dom.js` and `cdp_act.py shown()` read the displayed value; `dropdown` prints "already set". Rule: VERIFY BEFORE YOU FAIL. Status: fixed.
- **Workday Country Phone Code (Vermeer)** - a multi-select with a "Canada (+1)" chip, a Search box and a radio list; the value is the chip, not the input. Same read-the-displayed-value fix. Status: fixed.
- **Workday 'Select One' buttons / promptOption lists** - list renders ~0.5 s late; `dropdown` polls up to 6 s. Status: fixed (mock), untested live.
- **Workday click_filter overlay** - a transparent `data-automation-id=click_filter` div sits on Sign In / Create Account / Next buttons. It is not "covered"; a normal click goes to it. Status: fixed.
- **Workday Create Account** - three fields (Email, Password, Verify New Password) plus an "I agree" checkbox; `--label password` does not fill the verify field. Separate account per tenant. Status: fixed (rule).
- **Oracle yes/no radios (Ralliant)** - the real input may be hidden behind a styled label; a click on the input does nothing. Fix: `check` clicks the visible label and verifies, with fallbacks; `--near` picks the right question. Status: fixed (mock), untested live.
- **Several Yes/No groups share the label "No"** - `--label No` hits the first one. Use `check --label No --near "<question text>"`. Status: fixed.
- **Custom radios with only `aria-checked`** - `check` reads `aria-checked` when `.checked` does not exist. Status: fixed.
- **Intl phone country list (Deliveroo)** - an open country search box kept focus; `type` into City landed in it. Fix: `type` refuses when focus is on another element and says to press Escape. City/Location autocompletes need: type 3-4 letters, wait, click the suggestion. Status: fixed (check only), autocomplete untested live.
- **Native `<select>`** - use `cdp_act.py select`; custom lists use `dropdown`. Status: fixed.
- **Terms / privacy dialogs (Bombardier SuccessFactors)** - Accept stays disabled until the dialog's own scroll area is scrolled to the bottom (page scroll does nothing). Rule: CONSENT / TERMS DIALOGS. Status: fixed (rule), untested live.
- **Trap fields** ("for robots only", honeypot, beecatcher) - labelled TRAP FIELD in the inspector; never fill. Status: fixed.

## Page structure

- **Same-origin iframes (iCIMS, Cook Medical resume upload)** - controls and file inputs live inside an iframe. `find.js`, `dom.js`, `upload` search iframes. Cross-origin iframes are invisible; open the iframe URL as its own page. Status: fixed / open for cross-origin.
- **Open shadow roots (SmartRecruiters, Western Digital)** - walked by `find.js`, `dom.js`, `upload`. Closed shadow roots stay invisible. Status: fixed / open for closed.
- **Greenhouse embeds (Roblox, Lucid `/embed/job_app?for=...`)** - the form is a separate embed URL; recipe is in child_rules.md. Status: fixed (rule), partly live-ok.
- **Modal open on top of the page** - when a dialog/popup is open, `click`/`type`/`select`/`check` only act inside it. Status: fixed.
- **Page with no Next button after resume upload (Two Sigma)** - may auto-advance, or the button has another name / sits in an iframe. Rule: NO NEXT / CONTINUE BUTTON. Status: open (rule untested).
- **Chrome reorders its tab list** - tab indexes go stale; pick the tab per call. Status: fixed in selftests.

## Accounts, email and login

- **Separate account per company** (Workday, IBMid, iCIMS, SuccessFactors) - a rejected sign-in usually means no account yet: create one once, never a second password. Status: fixed (rule).
- **Account exists but password rejected (IBM)** - needs a manual reset; the agent cannot fix it. Status: open (owner).
- **Site password policy (Seagate SuccessFactors: 10-18 chars, mixed case, number or punctuation)** - the default password fails. Needs a compliant entry in the per-site password file (owner). Status: open.
- **Email verification codes (ByteDance, Workday, others)** - mail takes 30-90 s. `sleep 30`, then `gmail_otp.py --max-age-min 5`, at most 3 runs per listing, Resend once. Link-only emails: BLOCKED. Needs GMAIL_ADDRESS / GMAIL_APP_PASSWORD in the agent's shell. Status: fixed (rule), untested live.
- **Password echo** - inspectors must never read the value of text/password inputs. Status: fixed.

## Blockers that cannot be automated

- **CAPTCHA (DataDome, hCaptcha, reCAPTCHA: Veolia, Paycom, Match, LCS, Tektronix)** - never solved or bypassed; recorded BLOCKED with a reason starting 'CAPTCHA' and a MANUAL line to Discord. Status: open by policy.
- **Form option lists with no matching choice (Citadel GPA scale has no 4.33)** - use the profile rule: 3.75 as written, or 3.46 on a forced 4.0 scale. Status: fixed (profile).
- **LinkedIn-only postings, citizenship / clearance / US-school / grad-only roles** - skipped by `screen_queue.py` before an agent is started. Status: fixed.
- **Listings that need facts we do not have (employer addresses, professional reference)** - BLOCKED naming the exact field; add the fact to `scripts/data/applicant_profile.txt`. Status: open (LineVision employer addresses, True Rx reference).

## Template for new entries

- **<site / widget> (<company>)** - <what the page does> - <what failed> - <fix or rule> - Status: <fixed | live-ok | open>.
