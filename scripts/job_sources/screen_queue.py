#!/usr/bin/env python3
"""Screen queue rows over the CLI (no browser) and tell the parent which row is next. Standard library only.

  screen_queue.py next [--queue FILE] [-n N] [--run-log FILE] [--dry-run]
      Screens lazily, just before applying: walks the rows with no record yet in queue order. A Jobright row is
      fetched (or read from the cache) and run through the skip rules; a SKIP is written with record.py as
      INELIGIBLE, attempts 2 (never retried) and the walk goes on to the next row. Prints the first N rows that
      stay (default 1), each as:
        ROW <tab> idx country company title location url url_key role_key
        SCREEN <tab> OK|NO_DATA|NOT_SCREENED <tab> reason
        FLAGS <tab> TITLE_MASTERS,TITLE_PHD,EDU_SNIPPET,NO_DATA or NONE      (OK rows only)
        SENTENCE <tab> an exact posting sentence about graduation, enrollment or degree level   (zero or more)
      Lines printed before the chosen row, one per skipped row:
        SKIPPED <tab> idx company title reason       recorded as INELIGIBLE (with --dry-run: not recorded, "(dry run)")
        RECORD_FAILED <tab> idx company title url reason error
                                                     the skip could not be recorded; the row stays unrecorded, so a
                                                     later call tries again. The caller writes the record itself.
      NO_DATA (the page came back empty, e.g. rate limited) and NOT_SCREENED (another source, or a reapply row) rows
      are still applied to, with no sentences to judge. `next` ignores the failed-fetch cooldown and fetches with the
      normal back-off (it needs only a page or two per call). Prints  NONE: ...  when no row is left (it says so when
      some skips could not be recorded). This script never judges the graduation sentences; the caller compares them
      with the resume dates. A dry run records nothing but still fills the cache.
  screen_queue.py remaining [--queue FILE]
      Lists every row with no record yet and a count. No network, no screening.
  screen_queue.py screen [--queue FILE] [--dry-run] [--run-log FILE]
      Screens the whole queue at once (manual use). One line per row:  SKIP|OK|UNSCREENED <tab> queue# <tab> company
      <tab> title <tab> reason. Writes the SKIPs as INELIGIBLE like next does. A page that failed to load within the
      last 10 minutes is not fetched again (cooldown) and counts as NO_DATA.

Page facts (the fields the rules read, whether the page was closed, the company) are kept in data/screen_cache.json by
Jobright job id, so a page is fetched once, whichever command or process asks. The rules run on those facts every
time, so a rule change applies at once. Entries expire after 14 days. The cache is best effort: an unreadable or
malformed cache is treated as empty. Pages that came back empty are not kept; only the time of the failed fetch is.

Skip rules (only things the parent or subagent would block anyway):
  CLOSED       Jobright says the job is deleted/closed or 'no longer accepting applications'.
  CITIZEN      US listing marked citizen-only, or text says U.S. citizenship is required.
  CLEARANCE    US listing needs a security clearance (TS/SCI, secret, ability to obtain a clearance).
  NO_SPONSOR   US listing says no visa sponsorship now or in the future, or work authorization without sponsorship.
  GRAD_ONLY    Title says MS/Masters/PhD, or the education requirement names only Master's/PhD students.
  LINKEDIN     Jobright's only apply route is LinkedIn (isCompanySiteLink false, source 1): a sign-up wall, no employer form.
  US_SCHOOL    US listing requires enrollment at a school located in the United States (applicant attends SFU, Canada).
  GRAD_DATE    Jobright's 'Graduate by <term> <year>' is before the earliest graduation in the profile's range.
Rows from other sources (Simplify, direct ATS links) are passed through as NOT_SCREENED.
Pending reapply requests (reapply.py, the review UI's Reapply button) are read in as the first queue rows (source
'reapply', idx 0) even when queue.tsv lacks them; they are never screened, and records older than the request are ignored.
Rows whose source column names a source the owner turned off (sources.py, the review UI's Sources dialog) are dropped.
A row whose role key is recorded as APPLIED (by a run, or by hand with manual.py) is treated as done even under another
URL key, so the same job reached through another link is not applied to twice.
Queue format (tab separated): idx country company title location url posted source url_key role_key
"""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
try:
    import fcntl
except ImportError:  # Windows: no cross-process lock
    fcntl = None

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
QUEUE = os.path.join(config.SCRATCH, 'queue.tsv')
import portfolio  # noqa: E402
import reapply  # noqa: E402  owner requests to try a listing again (review UI)
import sources  # noqa: E402  job sources the owner turned off (review UI)
CACHE = os.path.join(DATA, 'screen_cache.json')
FAIL_COOLDOWN = 600  # seconds before the batch `screen` fetches a page again that came back empty
CACHE_DAYS = 14      # cache entries older than this are dropped on the next write
# Last month of each term, used for 'Graduate by <term> <year>'.
TERM_END = {'winter': 4, 'spring': 6, 'summer': 8, 'fall': 12, 'autumn': 12}
# The jobResult fields the rules read; these are what the cache keeps of a page.
FACT_KEYS = ('jobTitle', 'qualifications', 'detailQualifications', 'coreResponsibilities', 'jobSummary', 'isDeleted',
             'isCompanySiteLink', 'source', 'isCitizenOnly', 'isClearanceRequired', 'internGraduateDate')

CITIZEN = re.compile(r'\bu\.?\s?s\.?\s+citizen(ship)?\b[^.]{0,60}\b(required|requirement|must|only)|'
                     r'(must|required to) be an? \s*u\.?\s?s\.?\s+citizen|united states citizen(ship)? (is )?required|'
                     r'\bus persons? only\b|\bitar\b', re.I)
CLEARANCE = re.compile(r'\b(ts/sci|top secret|secret clearance|security clearance|active clearance|'
                       r'(obtain|maintain|hold) (a |an )?(government |dod )?clearance)\b', re.I)
NO_SPONSOR = re.compile(r'without (the )?(need for )?(current or future |future )?(visa |employment |immigration )?sponsorship|'
                        r'(cannot|can not|can\'t|unable to|will not|won\'t|does not|do not|not able to|is not able to)\s+'
                        r'(provide |offer |support )?(visa |immigration |employment )?sponsor|'
                        r'no (visa |h-?1b )?sponsorship|not eligible for (visa )?sponsorship|'
                        r'(legal |legally )?authori[sz]ation to work in the (u\.?s\.?|united states)[^.]{0,40}\b(is )?required|'
                        r'must be (legally )?authori[sz]ed to work in the (u\.?s\.?|united states)|'
                        r'must (have|possess|hold) (current |valid |legal |permanent )*(u\.?s\.? |united states )?work authori[sz]ation|'
                        r'(authori[sz]ed|authori[sz]ation|eligible) to work in the (u\.?s\.?|united states)[^.]{0,60}\b(now and in the future|both now and in the future)', re.I)
GRAD_TITLE = re.compile(r'\b(ms|m\.s\.|masters?|master\'s|ph\.?d|doctoral|graduate student)\b', re.I)
PHD_TITLE = re.compile(r'\b(ph\.?d|doctoral)\b', re.I)
GRAD_ONLY = re.compile(r'(pursuing|enrolled in|currently in|student in)\s+(a |an )?(master\'?s|masters|ms|ph\.?d|doctoral|graduate)', re.I)
US_SCHOOL = re.compile(r'(enrolled|pursuing)[^.]{0,60}(academic|degree|study)\s+(program|programme)[^.]{0,40}(physically )?(located )?in the (u\.?s\.?|united states)|(enrolled|enrollment|pursuing|attending|student)[^.]{0,80}(college|university|school|degree program|institution)[^.]{0,40}\b(located )?in the (u\.?s\.?|united states)\b|'
                       r'(u\.?s\.?|united states)[- ](based )?(accredited )?(college|university|institution|school)', re.I)
UNDERGRAD = re.compile(r'bachelor|undergrad|\bbs\b|\bb\.s\.|\bbsc\b', re.I)
# Hedged wording ('may require', 'preferred', 'a plus') is not a hard requirement: leave those to the subagent.
HEDGE = re.compile(r'\bmay\b|\bmight\b|\bpreferred\b|\ba plus\b|\bnice to have\b|\bsome positions\b|\bcertain positions\b', re.I)
# Posting sentences about graduation, enrollment or degree level.
EDU = re.compile(r"graduat|enrolled|enrollment|currently pursuing|pursuing a|final.year|rising|class of|returning (to|students?)|"
                 r"expected (graduation|to graduate)|\bmaster['\u2019]?s\b|\bmasters? (degree|student|program|candidate)|"
                 r"\bph\.?d\b|\bdoctora(l|te)\b|bachelor|undergrad", re.I)
NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
CLOSED = re.compile(r'this job has closed|no longer accepting applications', re.I)


def hard(rx, texts):
    return next((t for t in texts if rx.search(t) and not HEDGE.search(t)), None)


def norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def same_company(a, b):
    """'textron' and 'textron aviation' are the same company; 'meta' and 'metabase' are not."""
    return bool(a and b) and (a == b or a.startswith(b + ' ') or b.startswith(a + ' '))


def url_key(u):
    return (u or '').strip().lower().split('#')[0].split('?')[0].rstrip('/')


def job_id(url):
    """The 24-character job id of a Jobright detail-page URL, or None."""
    m = re.search(r'jobright\.ai/jobs/info/([0-9a-f]{24})', url or '')
    return m.group(1) if m else None


def resume_grad():
    """The EARLIEST graduation the applicant can state (applicant_profile.txt 'Graduation range'), as (year, month).
    A posting is too late for the applicant only if even that date is after its deadline."""
    g = portfolio.graduation()
    return g[1] if g else None


def records():
    """url_key -> newest record line parts, and list of (time, company-from-role-key)."""
    by_url, rows = {}, []
    try:
        lines = open(os.path.join(DATA, 'attempted_jobs.txt'), encoding='utf-8', errors='ignore').read().splitlines()
    except FileNotFoundError:
        lines = []
    asked = {k: r['ts'] for k, r in reapply.pending().items()}
    for line in lines:
        p = [x.strip() for x in line.split(' | ')]
        if len(p) < 6:
            continue
        if url_key(p[1]) in asked and p[0] <= asked[url_key(p[1])]:
            continue  # the owner asked to try it again: records from before the request do not count
        by_url[url_key(p[1])] = p
        rows.append((p[0], norm(p[2].split('|')[0])))
    return by_url, rows


def applied_roles():
    """Role keys recorded as APPLIED, by a run or by hand (manual.py): the same job reached through another URL (the
    employer's page instead of the Jobright listing) is not applied to twice. A reapply row is exempt (owner's choice)."""
    out = set()
    for name, col, need in (('attempted_jobs.txt', 2, 'APPLIED'), ('applied_jobs.txt', 5, None)):
        try:
            lines = open(os.path.join(DATA, name), encoding='utf-8', errors='ignore').read().splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            p = [x.strip() for x in line.split(' | ')]
            if len(p) > col and p[col] and (need is None or (len(p) > 3 and p[3] == need)):
                out.add(p[col])
    return out


def done_already(row, by_url, roles):
    return row['uk'] in by_url or (row['source'] != 'reapply' and bool(row['rk']) and row['rk'] in roles)


def read_queue(path):
    """The queue rows, with the owner's pending reapply requests (reapply.py) first."""
    out = reapply.queue_rows()
    asked = {r['uk'] for r in out}
    try:
        lines = open(path, encoding='utf-8', errors='ignore').read().splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        f = line.rstrip('\n').split('\t')
        if len(f) < 10 or not f[0].strip().isdigit():
            continue
        uk = url_key(f[8] or f[5])
        if uk in asked or not sources.is_on(f[7].strip()):  # a source the owner turned off: its rows are dropped
            continue
        out.append(dict(idx=int(f[0]), country=f[1], company=f[2], title=f[3], location=f[4], url=f[5],
                        posted=f[6], source=f[7], uk=uk, rk=f[9]))
    return out


_jr_lock = threading.Lock()   # the pipeline screens on several threads: one Jobright request at a time, spaced out
_jr_cache = {}                # job id -> (jobResult, html) for pages that loaded, so a listing is never fetched twice
_jr_last = [0.0]
_jr_blocked = [None]          # time.monotonic() of the last bot-check page; None if none yet
BOT_WINDOW = 120              # seconds after a bot check during which fetches make one quick attempt, no back-off
BOT_CHECK = re.compile(r'<title>[^<]*(security check|just a moment|attention required|verify you are human)', re.I)
_cache_lock = threading.Lock()
_mem = {'key': None, 'data': None}  # the parsed cache file and the (path, mtime, size) it was read at
JR_GAP = 1.5                  # seconds between the starts of two Jobright requests, whichever thread makes them


def jobright_company(html):
    """The dataSource.companyResult dict of a Jobright page (company name, size, description...), {} if absent."""
    m = NEXT_DATA.search(html or '')
    try:
        return json.loads(m.group(1))['props']['pageProps']['dataSource'].get('companyResult') or {}
    except Exception:
        return {}


def is_bot_check(html):
    """True for a bot-protection / challenge page: its title says so and it has no listing data. Retrying never helps."""
    return bool(html) and not NEXT_DATA.search(html) and bool(BOT_CHECK.search(html))


def fetch_jobright(url):
    """(jobResult, html) of a Jobright detail page; ({}, html) when it had no data; (None, None) for other URLs.
    Retries empty pages with a back-off, except a bot-check page (no retry, and for BOT_WINDOW seconds afterwards
    every fetch makes one attempt only); a failure is noted in the cache (the batch `screen` uses that as a cooldown)."""
    jid = job_id(url)
    if not jid:
        return None, None
    if jid in _jr_cache:
        return _jr_cache[jid]
    html, nd = '', None
    blocked = _jr_blocked[0] is not None and time.monotonic() - _jr_blocked[0] < BOT_WINDOW
    for wait in ((0,) if blocked else (0, 5, 20)):  # Jobright starts returning empty pages after ~30 quick requests; back off and retry
        if wait:
            time.sleep(wait)
        with _jr_lock:
            time.sleep(max(0.0, _jr_last[0] + JR_GAP - time.monotonic()))
            html = subprocess.run(['curl', '-sL', '-A', 'Mozilla/5.0', '-m', '40', 'https://jobright.ai/jobs/info/' + jid],
                                  capture_output=True, text=True).stdout
            _jr_last[0] = time.monotonic()
        nd = NEXT_DATA.search(html)
        if nd:
            break
        if is_bot_check(html):
            _jr_blocked[0] = time.monotonic()
            break
    try:
        _jr_cache[jid] = (json.loads(nd.group(1))['props']['pageProps']['dataSource']['jobResult'], html)
        return _jr_cache[jid]
    except Exception:
        cache_update(failed={jid: time.time()})
        return {}, html


@contextlib.contextmanager
def cache_lock():
    """Exclusive lock for a read-modify-write of the cache: a thread lock, plus a file lock across processes."""
    with _cache_lock:
        lf = None
        if fcntl:
            try:
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                lf = open(CACHE + '.lock', 'a')
                fcntl.flock(lf, fcntl.LOCK_EX)
            except OSError:
                if lf:
                    lf.close()
                lf = None
        try:
            yield
        finally:
            if lf:
                lf.close()  # closing releases the lock


def cache_load():
    """The cache as {'pages': {...}, 'failed': {...}}. Unreadable or malformed content reads as empty. The file is
    parsed again only when it changed. The result is shared: do not modify it."""
    try:
        st = os.stat(CACHE)
    except OSError:
        return {'pages': {}, 'failed': {}}
    key = (CACHE, st.st_mtime_ns, st.st_size)
    if _mem['key'] == key:
        return _mem['data']
    data = {'pages': {}, 'failed': {}}
    try:
        with open(CACHE, encoding='utf-8') as f:
            c = json.load(f)
        for k in data:
            if isinstance(c, dict) and isinstance(c.get(k), dict):
                data[k] = c[k]
    except (OSError, ValueError):
        pass
    _mem.update(key=key, data=data)
    return data


def cache_update(page=None, failed=None):
    """Merge page entries (job id -> entry) and failed-fetch times into the cache file (temp file + rename), dropping
    old entries. Best effort: a file error is ignored."""
    tmp = CACHE + '.%d.tmp' % os.getpid()
    try:
        with cache_lock():
            c = cache_load()
            pages, fails = dict(c['pages']), dict(c['failed'])
            pages.update(page or {})
            fails.update(failed or {})
            for jid in page or {}:
                fails.pop(jid, None)
            now = time.time()
            num = (int, float)
            pages = {k: v for k, v in pages.items()
                     if isinstance(v, dict) and isinstance(v.get('ts'), num) and now - v['ts'] < CACHE_DAYS * 86400}
            fails = {k: t for k, t in fails.items() if isinstance(t, num) and now - t < FAIL_COOLDOWN}
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'pages': pages, 'failed': fails}, f)
            os.replace(tmp, CACHE)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def cached_page(jid):
    """The cache entry of a job id if it has page facts, else None (missing or malformed)."""
    e = cache_load()['pages'].get(jid)
    return e if isinstance(e, dict) and isinstance(e.get('facts'), dict) and e['facts'] else None


def recently_failed(jid):
    t = cache_load()['failed'].get(jid)
    return isinstance(t, (int, float)) and time.time() - t < FAIL_COOLDOWN


def texts_of(jr):
    q = jr.get('qualifications') or {}
    t = list(q.get('mustHave') or []) + list(q.get('preferredHave') or [])
    dq = jr.get('detailQualifications')
    if isinstance(dq, list):
        t += dq
    t += list(jr.get('coreResponsibilities') or [])
    t.append(jr.get('jobSummary') or '')
    return [re.sub(r'\s+', ' ', str(x)).strip() for x in t if x]


def decide(row, jr, grad, closed=False):
    """Return (verdict, reason). jr is the page's jobResult (or its cached facts); closed: the page HTML said so."""
    if jr is None:
        return 'UNSCREENED', 'not a Jobright listing'
    if not jr:
        return 'UNSCREENED', 'Jobright page had no listing data'
    us = row['country'].upper() == 'US'
    title = jr.get('jobTitle') or row['title']
    texts = texts_of(jr)
    if jr.get('isDeleted') or closed:
        return 'SKIP', 'CLOSED: Jobright says the job has closed'
    if jr.get('isCompanySiteLink') is False and jr.get('source') == 1:
        return 'SKIP', 'LINKEDIN: the only apply route is a LinkedIn sign-up wall, no employer application form'
    if us:
        hit = hard(US_SCHOOL, texts)
        if hit:
            return 'SKIP', 'US_SCHOOL: requires enrollment at a school in the United States; applicant attends a Canadian university (%s)' % hit[:90]
        hit = hard(CITIZEN, texts)
        if jr.get('isCitizenOnly') or hit:
            return 'SKIP', 'CITIZEN: posting requires U.S. citizenship; applicant is a Canadian citizen' + (' (%s)' % hit[:90] if hit else '')
        hit = hard(CLEARANCE, texts)
        if jr.get('isClearanceRequired') or hit:
            return 'SKIP', 'CLEARANCE: posting requires a U.S. security clearance' + (' (%s)' % hit[:90] if hit else '')
        hit = hard(NO_SPONSOR, texts)
        if hit:
            return 'SKIP', 'NO_SPONSOR: posting requires US work authorization without sponsorship (%s)' % hit[:90]
    if GRAD_TITLE.search(title) and not UNDERGRAD.search(title):
        return 'SKIP', 'GRAD_ONLY: title is for Master\'s/PhD students; resume is a BSc'
    hit = next((t for t in texts if GRAD_ONLY.search(t) and not UNDERGRAD.search(t) and not HEDGE.search(t)), None)
    if hit:
        return 'SKIP', 'GRAD_ONLY: requires Master\'s/PhD students; resume is a BSc (%s)' % hit[:90]
    gd = jr.get('internGraduateDate') or ''
    m = re.search(r'graduate by (winter|spring|summer|fall|autumn) (\d{4})', gd, re.I)
    if m and grad:
        by = (int(m.group(2)), TERM_END[m.group(1).lower()])
        if grad > by:
            return 'SKIP', 'GRAD_DATE: graduation date too late (posting: %s; earliest possible: %d-%02d)' % (gd, grad[0], grad[1])
    return 'OK', gd or ''


def edu_sentences(jr):
    """The posting sentences that mention graduation, enrollment or degree level (whole short items, matching
    sentences of long ones, no repeats, at most 6), for the caller to compare with the resume dates."""
    out = []
    for t in texts_of(jr):
        parts = [t] if len(t) <= 220 else [x for x in re.split(r'(?<=[.;!?])\s+', t) if x]
        out += [x[:220] for x in parts if EDU.search(x)]
    return list(dict.fromkeys(out))[:6]


def page_flags(jr, sentences, title):
    flags = []
    if GRAD_TITLE.search(title) and not UNDERGRAD.search(title):
        if GRAD_TITLE.search(PHD_TITLE.sub('', title)):
            flags.append('TITLE_MASTERS')
        if PHD_TITLE.search(title):
            flags.append('TITLE_PHD')
    if sentences:
        flags.append('EDU_SNIPPET')
    if not texts_of(jr):
        flags.append('NO_DATA')
    return flags


def screen_page(row, grad=None, batch=False):
    """Screen one queue row: dict(status, verdict, reason, flags, sentences, company).
    status OK: Jobright page read (from the cache, else fetched and cached); NO_DATA: the page had no listing data;
    NOT_SCREENED: another source, or a reapply row (never screened). The rules run on every call.
    batch: the whole-queue `screen` run does not fetch a page that failed within FAIL_COOLDOWN; it is NO_DATA."""
    def res(status, verdict, reason, flags=None, sentences=(), company=''):
        return dict(status=status, verdict=verdict, reason=reason, flags=flags, sentences=list(sentences), company=company)

    if row['source'] == 'reapply':  # the owner chose to retry it: never screened out
        return res('NOT_SCREENED', 'OK', 'reapply requested by the owner')
    grad = grad if grad is not None else resume_grad()
    jid = job_id(row['url'])
    if not jid:
        return res('NOT_SCREENED', *decide(row, None, grad))
    entry = cached_page(jid)
    if entry:
        facts, closed, company = entry['facts'], bool(entry.get('closed')), str(entry.get('company') or '')
    else:
        if batch and recently_failed(jid):
            return res('NO_DATA', *decide(row, {}, grad))
        jr, html = fetch_jobright(row['url'])
        facts = {k: jr[k] for k in FACT_KEYS if k in jr} if jr else {}
        if not facts:
            return res('NO_DATA', *decide(row, {}, grad))
        closed, company = bool(CLOSED.search(html or '')), str(jobright_company(html).get('companyName') or '')
        cache_update(page={jid: dict(facts=facts, closed=closed, company=company, ts=time.time())})
    verdict, reason = decide(row, facts, grad, closed)
    sentences = edu_sentences(facts)
    return res('OK', verdict, reason, page_flags(facts, sentences, facts.get('jobTitle') or row['title']), sentences, company)


def screen_row(row, grad=None):
    """Run the rules on one queue row (Jobright rows are fetched or read from the cache, others pass): decide()'s
    (verdict, reason)."""
    r = screen_page(row, grad)
    return r['verdict'], r['reason']


def record_ineligible(row, reason, run_log=''):
    """Write the INELIGIBLE (attempts 2) record of a prescreen skip. Returns '' or the error text."""
    cmd = [sys.executable, config.script('record.py'), 'write', 'INELIGIBLE', '--url-key', row['url'],
           '--role-key', row['rk'], '--attempts', '2', '--reason', 'prescreen ' + reason]
    if run_log:
        cmd += ['--run-log', run_log, '--listing', '%s - %s' % (row['company'], row['title'])]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()[-200:] if r.returncode else ''


def cmd_screen(a):
    grad = resume_grad()
    if not grad:
        print('WARNING: no "Expected graduation (default)" line in %s (the "Graduation range" line sets the earliest '
              'date used); GRAD_DATE check is off' % portfolio.PROFILE)
    by_url, _ = records()
    roles = applied_roles()
    skipped = []
    for row in read_queue(a.queue):
        if done_already(row, by_url, roles):
            continue
        r = screen_page(row, grad, batch=True)
        verdict, reason = r['verdict'], r['reason']
        print('%s\t%d\t%s\t%s\t%s' % (verdict, row['idx'], row['company'][:30], row['title'][:60], reason), flush=True)
        if verdict != 'SKIP':
            continue
        skipped.append((row, reason))
        if a.dry_run:
            continue
        err = record_ineligible(row, reason, a.run_log)
        if err:
            print('  record failed: ' + err)
    print('\nscreened: %d skipped%s' % (len(skipped), ' (dry run, nothing recorded)' if a.dry_run else ''))


def remaining(queue):
    """Every queue row with no record yet (reapply rows first)."""
    by_url, _ = records()
    roles = applied_roles()
    return [row for row in read_queue(queue) if not done_already(row, by_url, roles)]


def fmt(row):
    return '\t'.join(str(row[k]) for k in ('idx', 'country', 'company', 'title', 'location', 'url', 'uk', 'rk'))


def cmd_next(a):
    grad = resume_grad()
    shown = failed = 0
    for row in remaining(a.queue):
        r = screen_page(row, grad)
        if r['verdict'] == 'SKIP':
            who = '%d\t%s\t%s' % (row['idx'], row['company'][:30], row['title'][:60])
            err = '' if a.dry_run else ' '.join(record_ineligible(row, r['reason'], a.run_log).split())
            if err:
                failed += 1
                print('RECORD_FAILED\t%s\t%s\t%s\t%s' % (who, row['url'], r['reason'], err), flush=True)
            else:
                print('SKIPPED\t%s\t%s%s' % (who, r['reason'], ' (dry run)' if a.dry_run else ''), flush=True)
            continue
        print('ROW\t' + fmt(row))
        print('SCREEN\t%s\t%s' % (r['status'], r['reason']))
        if r['status'] == 'OK':
            print('FLAGS\t' + (','.join(r['flags']) or 'NONE'))
            for t in r['sentences']:
                print('SENTENCE\t' + t)
        shown += 1
        if shown >= a.n:
            return
    if not shown:
        print('NONE: every queue row is recorded or skipped' +
              ('; %d skipped row(s) could not be recorded (RECORD_FAILED above)' % failed if failed else ''))


def cmd_remaining(a):
    out = remaining(a.queue)
    for row in out:
        print(fmt(row))
    print('remaining=%d capped=0' % len(out))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('screen'); p.add_argument('--queue', default=QUEUE); p.add_argument('--dry-run', action='store_true')
    p.add_argument('--run-log'); p.set_defaults(fn=cmd_screen)
    p = sub.add_parser('next'); p.add_argument('--queue', default=QUEUE); p.add_argument('--since')
    p.add_argument('-n', type=int, default=1); p.add_argument('--run-log'); p.add_argument('--dry-run', action='store_true')
    p.set_defaults(fn=cmd_next)
    p = sub.add_parser('remaining'); p.add_argument('--queue', default=QUEUE); p.add_argument('--since')  # --since is ignored
    p.set_defaults(fn=cmd_remaining)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
