# UI edge cases

Add an entry whenever an odd page or tool behaviour breaks a run. Format: **widget/site** - behaviour - handling. Status: fixed (mock-tested), live-ok, open.

## Widgets
- **react-select (Greenhouse; Lucid, Sony, Deliveroo)** - value is shown outside the empty `<input>`; tools saw "unfilled". `dom.js`/`dropdown` read the displayed value; "already set". fixed
- **Workday phone code (Vermeer)** - value is a chip, not the input. Same fix. fixed
- **Workday 'Select One' / promptOption** - list renders late; `dropdown` polls 6 s. fixed
- **Workday click_filter overlay** - transparent div over buttons is the clickable part, not "covered". `click` detects it (or a same-label sibling) and clicks through it with a real mouse click instead of waiting for Playwright's hit check. fixed (mock-tested)
- **Workday Create Account** - Email, Password, Verify New Password + agree box; account per tenant. fixed (rule)
- **Oracle yes/no radios (Ralliant)** - real input hidden behind a label. `check` clicks the label, verifies, has fallbacks. fixed
- **Several Yes/No groups** - use `check --label No --near "<question>"`. fixed
- **Phone country list (Deliveroo)** - open list steals focus; `type` refuses and says press Escape. City autocomplete: type 3-4 letters, click suggestion. fixed (autocomplete untested)
- **Terms/privacy dialog (Bombardier)** - Accept enables only after scrolling the dialog itself to the bottom. fixed (rule)
- **Trap fields** (robots only, honeypot) - never fill. fixed
- **Greenhouse phone-country select next to a Country label (Astronics)** - `dropdown --label Country` hits the flag + dial-code widget, which reads "+1", so "Canada" looked unchanged and the run stopped. Clicking an option now counts as success even if the shown text is the same. fixed (mock-untested)
- **Question text that is not a `<label>` (Neogen Workday)** - `--label` found nothing for yes/no buttons whose question is a plain div. `find.js` falls back to the tightest ancestor with one control and matching text. fixed (mock-untested)
- **Workday MM/DD/YYYY segments (Neogen)** - typing into Day/Year while Month holds focus is refused (`focus_elsewhere`). Rule: type the whole date digits into Month. fixed (rule)
- **Resume already attached by Simplify (Lucid)** - `upload` found no file input because the form showed the resume. Rule: look first. fixed (rule)
- **Greenhouse async react-select (Heartflow university/state)** - typing a partial name shows "No options"; needs another search form or an Other entry. open (rule only; not reproduced)
- **Oracle email verification (Tektronix/Ralliant)** - `gmail_otp.py` found no Gmail config in the subagent shell. It now reads `secrets/gmail.env` (environment variables still override). Live login works; no code seen yet. fixed (live-ok for login)
- **Custom dropdowns guessed and retried (Greenhouse)** - the agent never saw the options. `dropdown --list` opens, prints the options and closes; a failed pick also prints what was offered. fixed (mock-tested)

## Page structure
- **Iframes of any origin (iCIMS same-origin, Greenhouse cross-origin embeds)** and **open shadow roots (SmartRecruiters)** - since the Playwright switch every frame is searched by cdp_act/cdp_dom/upload, items tagged `[in iframe <host>]`. Closed shadow roots stay invisible to them (simplify_autofill pierces them with raw CDP). fixed (mock-tested; cross-origin live untested)
- **Greenhouse embed URLs (Roblox, Lucid, Workstream)** - careers page with `gh_jid=<ID>` hides the form in a cross-origin iframe. `goto https://job-boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>` (BOARD = `for=` in the iframe URL from cdp_dom.py, or the company slug). If it errors try `https://boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>`, then `https://job-boards.greenhouse.io/<BOARD>/jobs/<ID>`; note which form worked. Now only a fallback: the embedded form is reachable in place. fixed (recipe removed from child_rules.md)
- **Workday question hints** - Phone Device Type = Mobile; Country Phone Code = Canada (+1); State/Province = British Columbia; a Workday job page usually goes Apply, Apply Manually, Create Account or Sign In. `--label email|password|verifyPassword` match by automation id when no visible label. fixed (hints removed from child_rules.md)
- **Open modal** - actions only target controls inside it. fixed
- **No Next button after upload (Two Sigma)** - may auto-advance or be named differently; rule NO NEXT / CONTINUE BUTTON. open
- **Chrome reorders tabs** - resolve the tab index per call; `--tab` also takes the tab id (selftests use it). fixed
- **Browser dialogs (alert, confirm, leave-page)** - accepted as they appear (prompts dismissed) and printed as `DIALOG:` by the command that caused them, or by the next command. fixed (mock-tested)
- **A tab stuck loading, or showing a dialog, stalls a fresh CDP attach** - attaching waits on every tab (`Page.enable`), so connecting per command blocked ALL commands while any tab hung. The commands run in a persistent daemon that stays attached (browser.py); only its first attach can still stall, so start_agent_chrome.sh starts it while Chrome is idle. `tabs`/`close` fall back to Chrome's HTTP endpoints. fixed (mock-tested)
- **Playwright pauses every new tab until it has set it up** - its event loop must keep turning, so the daemon keeps it running while idle; otherwise new tabs stall. fixed (mock-tested)

## Accounts and email
- **Account per company** - rejected sign-in usually means no account: create once, never a second password. fixed
- **IBM** - account exists, password rejected; needs manual reset. open
- **Seagate SuccessFactors** - default password fails policy (10-18 chars, mixed, number/punct); needs a site entry. open
- **Email codes (ByteDance, Workday)** - take 30-90 s: `sleep 30`, `gmail_otp.py`, max 3 runs, Resend once; link-only = BLOCKED; needs GMAIL_* env. fixed (untested live)
- **Password echo** - inspectors never read text/password values. fixed
- **Login form inside an embedded frame** - `--secret password` uses the host of the frame the field is in, not the outer page. fixed (mock-tested)

## Not automatable
- **CAPTCHA (Veolia, Paycom, Match, LCS, Tektronix)** - never solved; BLOCKED + MANUAL line. open (policy)
- **No matching option (Citadel GPA scale)** - profile rule: 3.75, or 3.46 on a forced 4.0 scale. fixed
- **Missing facts (LineVision employer addresses, True Rx reference)** - add to `applicant_profile.txt`. open
