#!/usr/bin/env python3
"""What every agent tool shares: the listing's state, running browser commands and helper scripts, the clock, images.

No agent gets a shell or a file tool. Each tool is a typed function (browser_tools.py, resume_tools.py, applicant.py)
that runs a fixed command with arguments checked in code; every result passes through guard.scrub and is trimmed.

  Listing   one listing's state, shared by the applicant and its helpers (sites visited, screenshots, the page plan,
            sessions, the 15 minute clock, counters)
  Run       the deps of one agent run: the Listing, the role, and the brief a helper may act on
  browse(L, script, *args)   run a browser command (cdp_act, cdp_dom, ...) through the daemon; (exit code, text)
  script(L, name, *args)     run a helper script with a fixed argv, no shell; (exit code, text)
"""
import collections
import dataclasses
import os
import re
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import guard  # noqa: E402

MAX_OUT = 12000          # characters of one tool result
MAX_IMAGE = 8 * 1024 * 1024
LISTING_MINUTES = 15     # the per-listing clock (starts once the resume is chosen)
STATE_LINE = re.compile(r'^-> (\S+) \|', re.M)


def trim(text, limit=MAX_OUT):
    """text, or its start and end when longer than limit, saying how much was cut."""
    text = str(text or '')
    if len(text) <= limit:
        return text
    h = limit // 2
    return '%s\n... [%d of %d characters cut] ...\n%s' % (text[:h], len(text) - limit, len(text), text[-h:])


def run_argv(argv, timeout=120):
    """Run argv without a shell in the repo: (stdout, stderr, exit code); code None when it timed out or could not start."""
    try:
        p = subprocess.run([str(a) for a in argv], cwd=config.REPO, capture_output=True, text=True,
                           timeout=max(1, min(int(timeout), 900)), errors='replace')
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ''
        return out if isinstance(out, str) else out.decode(errors='replace'), 'timed out after %ds' % timeout, None
    except OSError as e:
        return '', 'cannot run %s: %s' % (argv[0], e), None
    return p.stdout or '', (p.stderr or '').strip(), p.returncode


def default_browser(script, argv, timeout=None):
    import browser
    return browser.dispatch(script, [str(a) for a in argv], timeout)


def default_runner(argv, timeout=120):
    return run_argv(argv, timeout)


@dataclasses.dataclass
class Listing:
    """One listing's state while the applicant works on it."""
    row: dict = dataclasses.field(default_factory=dict)  # the listing (company, title, country, url, uk, rk, ...)
    run_log: str = ''
    variant: str = ''                # 'retry': the applicant and its helpers use the retry models
    models: dict = dataclasses.field(default_factory=dict)  # role -> model, replacing the configured one (selftests)
    log: object = None               # agent_log.RunLog of the applicant's run
    browser: object = None           # browser(script, argv, timeout) -> (exit code, text)
    runner: object = None            # runner(argv, timeout) -> (stdout, stderr, exit code)
    deadline: float = 0              # time.monotonic() at which the whole run ends (0: none)
    clock: float = 0                 # time.monotonic() when the 15 minute clock started (0: not yet)
    visited: set = dataclasses.field(default_factory=set)      # sites (registrable domains) opened in this listing
    shots: dict = dataclasses.field(default_factory=dict)      # shot id -> {url, y, tab, n}
    actions: int = 0                 # browser actions so far (a screenshot is stale once another action ran)
    cookies_cleared: set = dataclasses.field(default_factory=set)
    email_runs: int = 0
    captcha_waits: set = dataclasses.field(default_factory=set)
    simplified: set = dataclasses.field(default_factory=set)   # page keys Simplify ran on
    graduation: str = ''             # the date chosen for this application
    resume_pdf: str = ''             # the resume PDF to upload
    tailor: str = ''                 # what the tailor did
    page: object = None              # form.PageState of the form page being filled
    pages: int = 0                   # form pages seen
    answered: list = dataclasses.field(default_factory=list)   # [page, label, value] set so far
    rulings: dict = dataclasses.field(default_factory=dict)    # question label (normalized) -> (action, value) the applicant ruled
    sessions: dict = dataclasses.field(default_factory=dict)   # session name -> Session
    submit_ok: bool = False          # the applicant approved Submit (the navigator may press it)
    pending: bool = False            # the PENDING record is written
    requests: int = 0                # model requests of the helpers so far
    counts: collections.Counter = dataclasses.field(default_factory=collections.Counter)  # capped calls: navigate, filler-N, validate


@dataclasses.dataclass
class Session:
    """A helper's run the applicant can continue with ask()."""
    role: str
    messages: list
    output: object = None
    asks: int = 0
    page: int = 0


@dataclasses.dataclass
class Run:
    """The deps of one agent run."""
    listing: Listing
    role: str
    brief: object = None             # filler: form.Brief; scout: the question ids it may reveal


def listing_of(ctx):
    d = ctx.deps
    return d.listing if isinstance(d, Run) else d


# ---- the clock --------------------------------------------------------------------------------------------------------

def start_clock(L):
    if not L.clock:
        L.clock = time.monotonic()


def minutes_used(L):
    return (time.monotonic() - L.clock) / 60 if L.clock else 0.0


def clock_state(L):
    """OK, WARN (80% used) or OVER."""
    m = minutes_used(L)
    return 'OVER' if m >= LISTING_MINUTES else 'WARN' if m >= LISTING_MINUTES * 0.8 else 'OK'


def clock_line(L):
    if not L.clock:
        return 'time: the 15 minute clock starts once the resume is chosen'
    s = clock_state(L)
    extra = {'WARN': ': finish cleanly, no more exploring', 'OVER': ': stop now and return FAILED "15 minute limit: <step>"'}.get(s, '')
    return 'time: %.1f of %d minutes used (%s%s)' % (minutes_used(L), LISTING_MINUTES, s, extra)


def seconds_left(L):
    left = (L.deadline - time.monotonic()) if L.deadline else 1e9
    if L.clock:  # a little past the clock, so the applicant can still record the outcome
        left = min(left, L.clock + LISTING_MINUTES * 60 + 120 - time.monotonic())
    return left


# ---- running commands -------------------------------------------------------------------------------------------------

def note_url(L, text):
    """Add the site of every page a browser command ended on to the sites visited."""
    for url in STATE_LINE.findall(text or ''):
        host = guard.host_of(url)
        if host and not guard.PRIVATE_HOST.match(host):
            L.visited.add(guard.site_of(host))


def browse(L, script, *args, timeout=None):
    """Run a browser command; (exit code, scrubbed text). Every command counts as an action (screenshots go stale)."""
    t = timeout or 60
    t = max(5, min(t, seconds_left(L))) if L.deadline or L.clock else t
    try:
        code, out = (L.browser or default_browser)(script, list(args), t)
    except Exception as e:
        code, out = 1, 'ERROR: %s' % e
    if script != 'cdp_dom' and args and args[0] not in ('look', 'at', 'focus', 'tabs', 'href', 'has-link'):
        L.actions += 1
    note_url(L, out)
    return code, guard.scrub(out or '')


def script(L, name, *args, timeout=120):
    """Run a helper script (a file name config.script finds) with fixed arguments; (exit code, scrubbed text)."""
    out, err, code = (L.runner or default_runner)([sys.executable, config.script(name)] + [str(a) for a in args], timeout)
    text = (out or '') + (('\n' + err) if err else '')
    return (code if code is not None else 1), guard.scrub(text)


# ---- images -----------------------------------------------------------------------------------------------------------

def image_result(data, media_type, note):
    """An image for the model. It goes in a separate user message, since some providers reject images in tool results."""
    from pydantic_ai import BinaryContent, ToolReturn
    return ToolReturn(return_value=note, content=[BinaryContent(data=data, media_type=media_type)])


def image_file(path, note):
    try:
        if os.path.getsize(path) > MAX_IMAGE:
            return 'error: the screenshot is too large'
        with open(path, 'rb') as f:
            return image_result(f.read(), 'image/png', note)
    except OSError as e:
        return 'error: no screenshot (%s)' % e
