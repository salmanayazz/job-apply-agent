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
- **Workday MM/DD/YYYY segments (Neogen, Symbotic work dates)** - the widget moves focus itself and reacts to key presses. The first fix typed the whole date into Month and let it auto-advance into Year, which appended to what Year held (`05/4202`) and was logged as success, so the agent retyped and corrupted three dates; a bad `--nth` silently fell back to the first date. `type` now fills box by box (focus, select, type, check), compares every box with the digits meant (exit 1 on a mismatch), and an out-of-range `--nth` is an error. Month comboboxes (react-select) are no longer taken for date boxes. fixed (mock-tested; live open)
- **Native `<input type=date>` (STERIS)** - inserted text is ignored, field stayed empty. `type` sets it from YYYY-MM-DD or MM/DD/YYYY and reads it back. fixed (mock-tested)
- **Clearing a field (ModMed)** - no way to confirm a field ended empty. `type --clear --value ""` empties it, presses Tab so the form saves, and reports the length. fixed (mock-tested)
- **Resume already attached by Simplify (Lucid)** - `upload` found no file input because the form showed the resume. Rule: look first. fixed (rule)
- **Dropzone clears its file input after taking the file (Greenhouse, Workday, Netflix/Eightfold)** - `upload` read `files.length` = 0 right after attaching and logged a failure while the page showed the file (6 of 9 failed on 2026-11-20); it also exited 0, so a real failure was never noticed, and `--nth 0` hit Lucid's cover-letter slot. `upload` now waits, counts it attached when the slot shows the file name, exits 1 otherwise, and prints the slot text and any file already shown. fixed (mock-tested)
- **Dropdown click that does not take (BDO Workday work authorization)** - option clicked, field still showed No, tool exited 0. Unchanged text is now a failure unless it is the wanted answer or a short form of the clicked option (the Astronics +1 case). 'Already set' needs whole-word equality ('No' is not 'None of the above'). fixed (mock-tested)
- **Yes / No as plain buttons (Ashby, Snowflake)** - no radio and no aria state, the selected one only has an active class; the inspector merged five YES/NO rows into one, and `check` could not target or verify them. `cdp_dom.py` lists CHOICE BUTTONS with question and selected answer; `check --label Yes --near "<question>"` clicks and verifies them. fixed (mock-tested; Ashby class name unverified live)
- **Workday questionnaire dropdowns (Danaher, Clearwater, Insmed, BDO)** - the question is plain text, and the button's aria-label holds only its current answer ('No Required'). The `--label` fallback stopped at Workday's 1px transparent validation input beside each button, so agents targeted 'Select One' and `--nth`, which shifted as answers were set and hit the wrong question. The fallback now ignores controls a person cannot see and climbs further; `--label "Select One"` is refused; `--near` rejects blocks that span several questions. fixed (mock-tested)
- **Dropdown that closes on a pick and shows it late (Teradata Gender, Ethnicity, Veteran)** - the A6 category check saw the pick as not taken yet and took other options on the page for a sub-list, so it exited 1 'category'. It now waits once more for the shown value and treats an option as a category only when the list it was clicked in stays open with new items. fixed (mock-tested)
- **Workday 'How did you hear' multiselect (NVIDIA)** - the typed search text was read as the answer (false 'already set'), and a category entry opens a sub-list instead of choosing. The value is read from the chips only; a category is opened and `--value "Category|Option"` picks inside it, a category alone exits 1 with the sub-list. fixed (mock-tested)
- **Native `<select>` given to `dropdown` (STERIS, Breezy)** - the OS list cannot be clicked. `dropdown` now chooses the option directly and checks the shown text. fixed (mock-tested)
- **Two fields with the same label, one covered (ByteDance sign-in form left under create-account)** - `--label Email` took the covered one. Equal matches covered by another element now go last, and the tool says how many matched. fixed (mock-tested)
- **`--near` text not found** - fell back to every match on the page; now matches nothing. `--near` alone targets the controls of that question. fixed (mock-tested)
- **Simplify panel controls** - the panel has its own disabled Submit and 'Complete N required fields' counter; Snowflake's run read them as the employer form's. Rule: judge the form only by its own controls. fixed (rule)
- **Simplify click not registered (Meta, STERIS)** - the button stayed and nothing filled until a second run. The script clicks once more after 20 s if the button is still there. Its tool call also needs more time than `--done-timeout` (NVIDIA's 30 s call cut it off). fixed
- **Simplify run twice / slow on embedded forms** - a second run on a filled page found no button and logged a failure (Ashby, Netflix); Greenhouse inside a cross-origin iframe finished after the 45 s timeout (Lucid). The script now reports success when the panel already says 'Autofill complete', reads the panel once more at the timeout, and the rules use 75 s. fixed
- **Greenhouse async react-select (Heartflow university/state)** - typing a partial name shows "No options"; needs another search form or an Other entry. open (rule only; not reproduced)
- **Oracle email verification (Tektronix/Ralliant)** - `gmail_otp.py` found no Gmail config in the subagent shell. It now reads `secrets/gmail.env` (environment variables still override). Live login works; no code seen yet. fixed (live-ok for login)
- **Custom dropdowns guessed and retried (Greenhouse)** - the agent never saw the options. `dropdown --list` opens, prints the options and closes; a failed pick also prints what was offered. fixed (mock-tested)

## Page structure
- **Iframes of any origin (iCIMS same-origin, Greenhouse cross-origin embeds)** and **open shadow roots (SmartRecruiters)** - since the Playwright switch every frame is searched by cdp_act/cdp_dom/upload, items tagged `[in iframe <host>]`. Closed shadow roots stay invisible to them (simplify_autofill pierces them with raw CDP). fixed (mock-tested; cross-origin live untested)
- **Greenhouse embed URLs (Roblox, Lucid, Workstream)** - careers page with `gh_jid=<ID>` hides the form in a cross-origin iframe. `goto https://job-boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>` (BOARD = `for=` in the iframe URL from cdp_dom.py, or the company slug). If it errors try `https://boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>`, then `https://job-boards.greenhouse.io/<BOARD>/jobs/<ID>`; note which form worked. Now only a fallback: the embedded form is reachable in place. fixed (recipe removed from application_prompt.md)
- **Workday question hints** - Phone Device Type = Mobile; Country Phone Code = Canada (+1); State/Province = British Columbia; a Workday job page usually goes Apply, Apply Manually, Create Account or Sign In. `--label email|password|verifyPassword` match by automation id when no visible label. fixed (hints removed from application_prompt.md)
- **Open modal** - actions only target controls inside it. fixed
- **Validation errors inside an embedded form (Lucid Greenhouse)** - `cdp_dom.py --text` printed only the top page's first 3000 characters, so errors after Submit inside the iframe were never seen and the run ended UNCONFIRMED. It now prints every frame's text (8000 per frame, `--text-limit`) and an ERROR / VALIDATION MESSAGES list; fields with aria-invalid are marked [INVALID]. fixed (mock-tested)
- **Employer posting closed while Jobright still lists it (Astera Labs, Heartflow Greenhouse)** - recorded FAILED, counted as a tool failure. Rule: BLOCKED with a reason starting 'CLOSED:'. The prescreen cannot see the employer page. fixed (rule)
- **Apply link redirects to the careers homepage (Bombardier SuccessFactors)** - an earlier run reached the form by clicking Apply twice, then stopped at a signature attestation. Cause unknown. open
- **No Next button after upload (Two Sigma)** - may auto-advance or be named differently; rule NO NEXT / CONTINUE BUTTON. open
- **Chrome reorders tabs** - resolve the tab index per call; `--tab` also takes the tab id (selftests use it). fixed
- **Browser dialogs (alert, confirm, leave-page)** - accepted as they appear (prompts dismissed) and printed as `DIALOG:` by the command that caused them, or by the next command. fixed (mock-tested)
- **A tab stuck loading, or showing a dialog, stalls a fresh CDP attach** - attaching waits on every tab (`Page.enable`), so connecting per command blocked ALL commands while any tab hung. The commands run in a persistent daemon that stays attached (browser.py); only its first attach can still stall, so start_agent_chrome.sh starts it while Chrome is idle. `tabs`/`close` fall back to Chrome's HTTP endpoints. fixed (mock-tested)
- **Playwright pauses every new tab until it has set it up** - its event loop must keep turning, so the daemon keeps it running while idle; otherwise new tabs stall. fixed (mock-tested)

## Accounts and email
- **Account per company** - rejected sign-in usually means no account: create once, never a second password. fixed
- **IBM** - account exists, password rejected; needs manual reset. open
- **Seagate SuccessFactors** - default password fails policy (10-18 chars, mixed, number/punct); needs a site entry. open
- **Workday link-only email verification (Badger Meter)** - `gmail_otp.py` printed the same 'no code' for an empty mailbox and a link-only email, so the agent waited for a code that never comes. It now lists the matching messages and says VERIFICATION LINK ONLY. fixed (untested live)
- **ADP Workforce Now (iA)** - sign-in failed and the agent reached ADP's employee Self Service Registration (asks for a registration code), which is not the candidate flow. open
- **Code split into one box per digit (Oracle, Workday email verification)** - focus jumps to the first empty box and on after each digit, so `type` refused every box (`focus_elsewhere`, 15 times on 2026-11-21). `type` on the first box with the whole code now fills every box with key presses and checks the joined result. fixed (mock-tested)
- **Redirect loop on a site applied to before (Teradata)** - ERR_TOO_MANY_REDIRECTS in Chrome on apply and login, while curl reached the page; stale sign-in cookies from the earlier application. New `cdp_act.py cookies --clear <domain>`; rule: clear once, reload, sign in. fixed (rule + tool; live untested)
- **Email codes (ByteDance, Workday)** - take 30-90 s: `sleep 30`, `gmail_otp.py`, max 3 runs, Resend once; link-only = BLOCKED; needs GMAIL_* env. fixed (untested live)
- **Password echo** - inspectors never read text/password values. fixed
- **Login form inside an embedded frame** - `--secret password` uses the host of the frame the field is in, not the outer page. fixed (mock-tested)

## Not automatable
- **CAPTCHA (Veolia, Paycom, Match, LCS, Tektronix)** - never solved; BLOCKED + MANUAL line. open (policy)
- **No matching option (Citadel GPA scale)** - profile rule: 3.75, or 3.46 on a forced 4.0 scale. fixed
- **Missing facts (LineVision employer addresses, True Rx reference)** - add to `professional-portfolio/applicant_profile.txt`. open
