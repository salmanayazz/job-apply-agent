# UI edge cases

Add an entry whenever an odd page or tool behaviour breaks a run. Format: **widget/site** - behaviour - handling. Status: fixed (mock-tested), live-ok, open.

## Widgets
- **react-select (Greenhouse; Lucid, Sony, Deliveroo)** - value is shown outside the empty `<input>`; tools saw "unfilled". `dom.js`/`dropdown` read the displayed value; "already set". fixed
- **Workday phone code (Vermeer)** - value is a chip, not the input. Same fix. fixed
- **Workday 'Select One' / promptOption** - list renders late; `dropdown` polls 6 s. fixed
- **Workday click_filter overlay** - transparent div over buttons is normal, not "covered". fixed
- **Workday Create Account** - Email, Password, Verify New Password + agree box; account per tenant. fixed (rule)
- **Oracle yes/no radios (Ralliant)** - real input hidden behind a label. `check` clicks the label, verifies, has fallbacks. fixed
- **Several Yes/No groups** - use `check --label No --near "<question>"`. fixed
- **Phone country list (Deliveroo)** - open list steals focus; `type` refuses and says press Escape. City autocomplete: type 3-4 letters, click suggestion. fixed (autocomplete untested)
- **Terms/privacy dialog (Bombardier)** - Accept enables only after scrolling the dialog itself to the bottom. fixed (rule)
- **Trap fields** (robots only, honeypot) - never fill. fixed

## Page structure
- **Same-origin iframes (iCIMS)** and **open shadow roots (SmartRecruiters)** - searched by find/dom/upload. Cross-origin iframes and closed shadow roots stay invisible. open
- **Greenhouse embed URLs (Roblox, Lucid, Workstream)** - careers page with `gh_jid=<ID>` hides the form in a cross-origin iframe. `goto https://job-boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>` (BOARD = `for=` in the iframe URL from cdp_dom.py, or the company slug). If it errors try `https://boards.greenhouse.io/embed/job_app?for=<BOARD>&token=<ID>`, then `https://job-boards.greenhouse.io/<BOARD>/jobs/<ID>`; note which form worked. fixed (recipe removed from child_rules.md)
- **Workday question hints** - Phone Device Type = Mobile; Country Phone Code = Canada (+1); State/Province = British Columbia; a Workday job page usually goes Apply, Apply Manually, Create Account or Sign In. `--label email|password|verifyPassword` match by automation id when no visible label. fixed (hints removed from child_rules.md)
- **Open modal** - actions only target controls inside it. fixed
- **No Next button after upload (Two Sigma)** - may auto-advance or be named differently; rule NO NEXT / CONTINUE BUTTON. open
- **Chrome reorders tabs** - resolve the tab index per call. fixed

## Accounts and email
- **Account per company** - rejected sign-in usually means no account: create once, never a second password. fixed
- **IBM** - account exists, password rejected; needs manual reset. open
- **Seagate SuccessFactors** - default password fails policy (10-18 chars, mixed, number/punct); needs a site entry. open
- **Email codes (ByteDance, Workday)** - take 30-90 s: `sleep 30`, `gmail_otp.py`, max 3 runs, Resend once; link-only = BLOCKED; needs GMAIL_* env. fixed (untested live)
- **Password echo** - inspectors never read text/password values. fixed

## Not automatable
- **CAPTCHA (Veolia, Paycom, Match, LCS, Tektronix)** - never solved; BLOCKED + MANUAL line. open (policy)
- **No matching option (Citadel GPA scale)** - profile rule: 3.75, or 3.46 on a forced 4.0 scale. fixed
- **Missing facts (LineVision employer addresses, True Rx reference)** - add to `applicant_profile.txt`. open
