#!/usr/bin/env python3
"""The browser tools of the navigator, scout and filler. Each tool runs one fixed browser command (cdp_act, cdp_dom,
simplify_autofill through the daemon) with its arguments checked in code first:

- URLs: only the listing, a site this listing already visited, or a URL the current page links to (guard.url_problem);
  the browser itself also blocks the private network.
- Clicks: the scout and the filler may not press controls that move the form on (Next, Submit, Apply, Save, sign in);
  the navigator may not press Submit until the applicant approved it. The check runs on the element actually clicked.
- Typing: values shaped like ID or card numbers are refused; passwords and the email are typed by type_secret, which
  never shows them; the filler types only values of its brief, into the questions of its brief.
- Screenshots and positions are in page CSS pixels; click_at takes the id of the newest screenshot and refuses a stale one.

TOOLSETS at the end lists each role's tools.
"""
import json
import os
import sys
import time
from typing import Literal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import guard  # noqa: E402
import tools  # noqa: E402
from tools import browse, trim, listing_of  # noqa: E402
from pydantic_ai import RunContext  # noqa: E402

SUBMIT_DENY = r'\bsubmit\b|\bsend (my |the |your )?application\b|\b(finish|complete) (my |the |your )?application\b'
MOVE_ON = (r'|^\W*(next|continue|apply|apply now|start|save|save (and|&) continue|review|sign ?in|log ?in|sign ?up|register|'
           r'create (an )?account|back|previous|cancel|start over|withdraw|discard)\b')
HELPER_DENY = SUBMIT_DENY + MOVE_ON
NAV_KEYS = ('Enter', 'Tab', 'Escape', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
            'PageDown', 'PageUp', 'Home', 'End', 'Space')
MAX_WAIT = 30


def deny_for(ctx):
    role, L = ctx.deps.role, listing_of(ctx)
    if role == 'navigator':
        return '' if L.submit_ok else SUBMIT_DENY
    return HELPER_DENY


def out(code, text):
    """A tool result: the command's text, trimmed, with its exit code when it failed."""
    text = trim(text.strip())
    return text if code == 0 else '%s\n[exit %s]' % (text, code)


def act(ctx, *args, timeout=60):
    return out(*browse(listing_of(ctx), 'cdp_act', *args, timeout=timeout))


# ---- reading the page -------------------------------------------------------------------------------------------------

def read_page(ctx: RunContext[tools.Run], all_clickables: bool = False, full: bool = False) -> str:
    """Read the open page: URL, form questions (label, type, required, filled, a ref for each control), the buttons and
    links of the form area (all_clickables: every clickable on the page), error messages, CAPTCHA frames and dialogs.
    full: also list every other element the page makes interactive (custom widgets), for when a field, option or
    control is missing from the normal read.
    Refs (e12, f1:e3) name one element each; read the page again after it changes."""
    flags = ['--full'] if full else ['--all'] if all_clickables else []
    return out(*browse(listing_of(ctx), 'cdp_dom', '--refs', *flags, timeout=90))


def page_text(ctx: RunContext[tools.Run]) -> str:
    """The visible text of every frame of the open page (for confirmations, error messages, a posting)."""
    return out(*browse(listing_of(ctx), 'cdp_dom', '--refs', '--text', timeout=90))


def take_shot(L):
    """A viewport screenshot registered as the newest shot: the ToolReturn with the image, or an error text."""
    n = len(L.shots) + 1
    os.makedirs(config.SCRATCH, exist_ok=True)
    path = os.path.join(config.SCRATCH, 'look-%d.png' % (n % 6))
    code, text = browse(L, 'cdp_act', 'look', path, timeout=40)
    try:
        meta = json.loads(text.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return out(code or 1, text)
    sid = 's%d' % n
    L.shots[sid] = {'url': meta.get('url'), 'y': meta.get('y'), 'w': meta.get('w'), 'h': meta.get('h'), 'actions': L.actions}
    return tools.image_file(path, 'screenshot %s of %s (%dx%d CSS pixels, scrolled to y=%s)' % (
        sid, (meta.get('url') or '')[:120], meta.get('w', 0), meta.get('h', 0), meta.get('y')))


def look(ctx: RunContext[tools.Run]):
    """Screenshot of the visible part of the page, with its id. Positions in it are page CSS pixels, the ones
    click_at takes; it goes stale as soon as any other action runs."""
    return take_shot(listing_of(ctx))


# ---- acting on the page -----------------------------------------------------------------------------------------------

def click(ctx: RunContext[tools.Run], ref: str) -> str:
    """Click the element with that ref (from read_page). Prints the page's URL and title afterwards."""
    deny = deny_for(ctx)
    return act(ctx, 'click', '--ref', ref, *(['--deny', deny] if deny else []))


def click_at(ctx: RunContext[tools.Run], shot_id: str, x: int, y: int) -> str:
    """Click at position x, y of screenshot shot_id (CSS pixels of that screenshot), for a control no ref reaches.
    Refused when the screenshot is stale (another action ran since) or the point is inside a CAPTCHA or other frame."""
    L = listing_of(ctx)
    s = L.shots.get(shot_id)
    if not s:
        return 'refused: no screenshot %r; call look first' % shot_id
    if s['actions'] != L.actions or shot_id != 's%d' % len(L.shots):
        return 'refused: screenshot %s is stale (the page may have changed); call look again' % shot_id
    if not (0 <= x < (s.get('w') or 1e9) and 0 <= y < (s.get('h') or 1e9)):
        return 'refused: %d,%d is outside the screenshot' % (x, y)
    deny = deny_for(ctx) or r'(?!x)x'  # (a pattern that matches nothing still refuses points inside frames)
    return act(ctx, 'click', '--xy', x, y, '--deny', deny)


def scroll(ctx: RunContext[tools.Run], direction: Literal['down', 'up', 'top', 'bottom'] = 'down', pixels: int = 600) -> str:
    """Scroll the page."""
    amount = direction if direction in ('top', 'bottom') else str(abs(int(pixels)) * (-1 if direction == 'up' else 1))
    return act(ctx, 'scroll', amount)


def press_key(ctx: RunContext[tools.Run], key: Literal[NAV_KEYS]) -> str:
    """Press a key at the focused element."""
    if key == 'Enter' and ctx.deps.role != 'navigator':
        return 'refused: Enter can submit the form; click the control instead'
    return act(ctx, 'key', key)


def helper_key(ctx: RunContext[tools.Run], key: Literal['Tab', 'Escape', 'Backspace', 'ArrowUp', 'ArrowDown', 'ArrowLeft',
                                                         'ArrowRight', 'PageDown', 'PageUp', 'Home', 'End', 'Space']) -> str:
    """Press a key at the focused element (Escape closes an open list or popup)."""
    return act(ctx, 'key', key)


helper_key.__name__ = 'press_key'


def wait(ctx: RunContext[tools.Run], seconds: int) -> str:
    """Wait a few seconds (at most 30) for the page, then report its state."""
    time.sleep(max(1, min(int(seconds), MAX_WAIT)))
    return act(ctx, 'tabs')


# ---- navigator ----------------------------------------------------------------------------------------------------------

def _url_check(ctx, url):
    L = listing_of(ctx)

    def linked(u):
        return browse(L, 'cdp_act', 'has-link', u, timeout=30)[0] == 0
    return guard.url_problem(url, L.visited, linked, L.row.get('url', ''))


def goto(ctx: RunContext[tools.Run], url: str) -> str:
    """Open a URL in the current tab: the listing URL, a page of a site this application already visited, or a URL the
    current page links to (link_target reads one)."""
    why = _url_check(ctx, url)
    return 'refused: ' + why if why else act(ctx, 'goto', url, timeout=90)


def new_tab(ctx: RunContext[tools.Run], url: str) -> str:
    """Open a URL in a new tab (same rules as goto)."""
    why = _url_check(ctx, url)
    return 'refused: ' + why if why else act(ctx, 'new', url, timeout=90)


def tabs(ctx: RunContext[tools.Run]) -> str:
    """List the open tabs (index, active, title, URL)."""
    return act(ctx, 'tabs')


def switch_tab(ctx: RunContext[tools.Run], tab: int) -> str:
    """Make tab number `tab` (from tabs) the active one."""
    return act(ctx, 'activate', '--tab', tab)


def close_tab(ctx: RunContext[tools.Run], tab: int) -> str:
    """Close tab number `tab` (from tabs)."""
    return act(ctx, 'close', '--tab', tab)


def reload(ctx: RunContext[tools.Run]) -> str:
    """Reload the active tab (a page that stopped responding). Whatever was typed on it is lost."""
    return act(ctx, 'reload', timeout=90)


def link_target(ctx: RunContext[tools.Run], ref: str) -> str:
    """The URL a link points to, without clicking it."""
    return act(ctx, 'href', '--ref', ref)


def type_text(ctx: RunContext[tools.Run], ref: str, value: str) -> str:
    """Type a value into the field with that ref, replacing what it holds (search boxes, one-time codes; a code shown
    as one box per character goes into the first box whole). Never a password or the email: use type_secret."""
    why = guard.value_problem(value, profile_text())
    return why or act(ctx, 'type', '--ref', ref, '--value', value, '--clear')


def type_secret(ctx: RunContext[tools.Run], ref: str, which: Literal['email', 'password']) -> str:
    """Type the account email or the site's password into the field with that ref. The value is never shown; the
    result names the password entry used (chosen by the page's host)."""
    return act(ctx, 'type', '--ref', ref, '--secret', which, '--clear')


def wait_for_text(ctx: RunContext[tools.Run], text: str, seconds: int = 15) -> str:
    """Wait until the page shows that text (at most `seconds`, up to 30)."""
    return act(ctx, 'wait', '--text', text, '--timeout', max(1, min(int(seconds), MAX_WAIT)), timeout=45)


def clear_cookies(ctx: RunContext[tools.Run]) -> str:
    """Delete the current site's cookies (a redirect loop from stale sign-in state). Once per site."""
    L = listing_of(ctx)
    code, text = browse(L, 'cdp_act', 'tabs')
    url = (tools.STATE_LINE.findall(text) or [''])[-1] or next((w for w in text.split() if w.startswith('http')), '')
    site = guard.site_of(guard.host_of(url)) if url else ''
    if not site:
        return 'error: cannot tell the current site'
    if site in L.cookies_cleared:
        return 'refused: the cookies of %s were already cleared once' % site
    L.cookies_cleared.add(site)
    return act(ctx, 'cookies', '--clear', site)


def save_posting(ctx: RunContext[tools.Run]) -> str:
    """Save the open page as this application's job posting (the employer's own page with the description; the
    aggregator's listing is refused). The owner reviews every application against it."""
    code, text = tools.script(listing_of(ctx), 'attempt.py', 'posting', timeout=90)
    return out(code, text)


def _site_host(L):
    code, text = browse(L, 'cdp_act', 'tabs')
    urls = tools.STATE_LINE.findall(text)
    return guard.host_of(urls[-1]) if urls else ''


def email_code(ctx: RunContext[tools.Run], sender: str = '') -> str:
    """Fetch the newest one-time codes from the mailbox (it waits up to 30 s for a new email by itself, so call it right
    after the site sends one). sender: part of the sender's name or address, to narrow it. At most 3 email checks per
    listing (this and open_verify_link together). Prints the codes, newest first."""
    L = listing_of(ctx)
    if L.email_runs >= 3:
        return 'refused: the mailbox was checked 3 times already for this listing'
    L.email_runs += 1
    args = ['--max-age-min', 5, '--json'] + (['--from', sender] if sender else [])
    code, text = tools.script(L, 'gmail_otp.py', *args, timeout=60)
    return out(code, text) + '\n(email checks left: %d)' % (3 - L.email_runs)


def open_verify_link(ctx: RunContext[tools.Run], sender: str = '') -> str:
    """When the site emailed a verification or activation link: open the newest link that leads back to the current
    page's own site in a new tab. Links to any other host are never opened. The link itself is not shown. Counts as an
    email check."""
    L = listing_of(ctx)
    if L.email_runs >= 3:
        return 'refused: the mailbox was checked 3 times already for this listing'
    host = _site_host(L)
    if not host:
        return 'error: cannot tell the current site'
    L.email_runs += 1
    args = ['--links', '--site', host, '--max-age-min', 10] + (['--from', sender] if sender else [])
    o, err, code = (L.runner or tools.default_runner)([sys.executable, config.script('gmail_otp.py')] + [str(a) for a in args], 60)
    try:
        links = json.loads(o or '[]')
    except ValueError:
        links = []
    if code != 0 or not links:
        hosts = guard.scrub((err or '').strip()[-300:])
        return 'no verification link to %s found (exit %s)%s' % (guard.site_of(host), code, ('; other hosts: ' + hosts) if hosts else '')
    link = links[0]['link']
    if guard.site_of(guard.host_of(link)) != guard.site_of(host):
        return 'refused: the newest link is not on %s' % guard.site_of(host)
    code, text = browse(L, 'cdp_act', 'new', link, timeout=90)
    text = text.replace(link, '[verification link]')
    return 'opened the verification link from %s in a new tab:\n%s' % (links[0].get('host', ''), out(code, text))


def captcha_wait(ctx: RunContext[tools.Run]) -> str:
    """A CAPTCHA challenge is SHOWN (read_page says so): wait 20 seconds once, without touching it, then read the page
    again. Some challenges clear by themselves. Once per page."""
    L = listing_of(ctx)
    host = _site_host(L)
    if host in L.captcha_waits:
        return 'refused: already waited once for the CAPTCHA on %s; try the page\'s own Next or Submit, or report it' % host
    L.captcha_waits.add(host)
    time.sleep(20)
    return read_page(ctx)


def note_outcome(ctx: RunContext[tools.Run], area: Literal['signin', 'account_create', 'email_verify', 'captcha', 'consent_dialog',
                                                           'location_autocomplete', 'submit'], ok: bool, detail: str = '') -> str:
    """Log how a step went, success or failure (the owner measures error rates from it)."""
    import metrics
    L = listing_of(ctx)
    metrics.log(area, ok, host=_site_host(L), detail=guard.scrub(detail)[:200])
    return 'logged'


# ---- filler ---------------------------------------------------------------------------------------------------------------

def _brief_item(ctx, qid):
    brief = ctx.deps.brief
    item = brief.items.get(qid) if brief else None
    return item, ('refused: %s is not a question of your brief' % qid) if item is None else ''


def set_answer(ctx: RunContext[tools.Run], question: str) -> str:
    """Set a question of your brief to its value with the standard command for its control (type, select, check,
    dropdown, upload). Prints what the field shows afterwards."""
    import form
    item, why = _brief_item(ctx, question)
    if why:
        return why
    L = listing_of(ctx)
    page = form.read_page(L)
    q = form.lookup(page, item.id, item.label, item.type)
    if not q:
        return 'error: the question is not on the page now (read_page)'
    lines = form.apply_one(L, q, item.value)
    return '\n'.join(lines)


def list_options(ctx: RunContext[tools.Run], question: str) -> str:
    """Open the dropdown or searchable list of a question of your brief and list its options, each with a ref. The
    list stays open: pick one with pick_option, or press Escape."""
    import form
    item, why = _brief_item(ctx, question)
    if why:
        return why
    code, text = browse(listing_of(ctx), 'cdp_act', 'dropdown', '--ref', form.control_ref(item.id), '--list', '--json', timeout=60)
    opts, n, left_open = form.parse_options(text)
    ctx.deps.brief.options[question] = {o['ref']: o['text'] for o in opts}
    return out(code, text)


def pick_option(ctx: RunContext[tools.Run], question: str, option_ref: str) -> str:
    """Click an option that list_options listed for that question. Only an option whose text equals the brief's value or
    contains it as whole words is allowed."""
    from answers import same_answer
    item, why = _brief_item(ctx, question)
    if why:
        return why
    text = ctx.deps.brief.options.get(question, {}).get(option_ref)
    if text is None:
        return 'refused: %s is not an option list_options listed for %s' % (option_ref, question)
    if not any(same_answer(text, [p]) for p in item.picks()):
        return 'refused: option %r does not match the value %r' % (text, item.value)
    return act(ctx, 'click', '--ref', option_ref)


def type_into(ctx: RunContext[tools.Run], question: str, text: str) -> str:
    """Type into the field of a question of your brief, replacing what it holds. The text must be the brief's value
    or the start of it (a few letters to search a list)."""
    item, why = _brief_item(ctx, question)
    if why:
        return why
    if not item.allows(text):
        return 'refused: the text must be the brief\'s value %r or its start' % item.value
    import form
    return act(ctx, 'type', '--ref', form.control_ref(item.id), '--value', text, '--clear')


def type_at_focus(ctx: RunContext[tools.Run], text: str) -> str:
    """Type at the focused element with the keyboard (after click_at on a field no ref reaches). The text must be one of
    your brief's values, or the start of one."""
    brief = ctx.deps.brief
    if not brief or not any(i.allows(text) for i in brief.items.values()):
        return 'refused: the text must be one of your brief\'s values, or the start of one'
    code, focus = browse(listing_of(ctx), 'cdp_act', 'focus')
    return 'focus: %s\n%s' % (focus.strip(), act(ctx, 'type-text', '--value', text))


type_at_focus.__name__ = 'type_text'


def upload(ctx: RunContext[tools.Run], question: str) -> str:
    """Attach the brief's file to a file question of your brief (click its Remove button first when it shows another file)."""
    item, why = _brief_item(ctx, question)
    if why:
        return why
    if item.type != 'file':
        return 'refused: %s is not a file question' % question
    import form
    return act(ctx, 'upload', '--ref', form.control_ref(item.id), '--file', item.value, timeout=90)


def profile_text():
    try:
        import portfolio
        with open(portfolio.PROFILE, encoding='utf-8', errors='replace') as f:
            return f.read()
    except Exception:
        return ''


PAGE = [read_page, page_text, look, click, click_at, scroll]
TOOLSETS = {
    'navigator': PAGE + [press_key, wait, goto, new_tab, tabs, switch_tab, close_tab, reload, link_target, type_text,
                         type_secret, wait_for_text, clear_cookies, save_posting, email_code, open_verify_link,
                         captcha_wait, note_outcome],
    'scout': PAGE + [helper_key],
    'filler': PAGE + [helper_key, wait, set_answer, list_options, pick_option, type_into, type_at_focus, upload],
}
