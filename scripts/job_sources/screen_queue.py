#!/usr/bin/env python3
"""Screen the apply queue before any subagent runs, and tell the parent which row is next. Standard library only.

  screen_queue.py screen [--queue FILE] [--dry-run] [--run-log FILE]
      For every queue row with no record yet that is a Jobright listing, fetch the listing data (no browser) and
      skip it when it cannot be applied to. Each skip is written with record.py as INELIGIBLE, attempts 2, so it is
      never retried. Prints one line per row:  SKIP|OK|UNSCREENED <tab> queue# <tab> company <tab> title <tab> reason
      and at the end a DISCORD block (parent's 'FAILED: company - role - Reason: ... <link>' format) to send as one message.
  screen_queue.py next [--queue FILE] [--since ISO] [-n N]
      Prints the next N rows (default 1) that have no record yet, skipping any company that already has a record
      since --since (the run start; default: the last 12 hours). Use this instead of counting queue positions.
  screen_queue.py remaining [--queue FILE] [--since ISO]
      Same as next, but lists every remaining row and a count.

Skip rules (only things the parent or subagent would block anyway):
  CLOSED       Jobright says the job is deleted/closed or 'no longer accepting applications'.
  CITIZEN      US listing marked citizen-only, or text says U.S. citizenship is required.
  CLEARANCE    US listing needs a security clearance (TS/SCI, secret, ability to obtain a clearance).
  NO_SPONSOR   US listing says no visa sponsorship now or in the future, or work authorization without sponsorship.
  GRAD_ONLY    Title says MS/Masters/PhD, or the education requirement names only Master's/PhD students.
  LINKEDIN     Jobright's only apply route is LinkedIn (isCompanySiteLink false, source 1): a sign-up wall, no employer form.
  US_SCHOOL    US listing requires enrollment at a school located in the United States (applicant attends SFU, Canada).
  GRAD_DATE    Jobright's 'Graduate by <term> <year>' is before the earliest graduation in the profile's range.
Rows from other sources (Simplify, direct ATS links) are passed through as UNSCREENED.
Pending reapply requests (reapply.py, the review UI's Reapply button) are read in as the first queue rows (source
'reapply', idx 0) even when queue.tsv lacks them; they are never screened, and records older than the request are ignored.
Rows whose source column names a source the owner turned off (sources.py, the review UI's Sources dialog) are dropped.
A row whose role key is recorded as APPLIED (by a run, or by hand with manual.py) is treated as done even under another
URL key, so the same job reached through another link is not applied to twice.
Queue format (tab separated): idx country company title location url posted source url_key role_key
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
QUEUE = os.path.join(config.SCRATCH, 'queue.tsv')
import portfolio  # noqa: E402
import reapply  # noqa: E402  owner requests to try a listing again (review UI)
import sources  # noqa: E402  job sources the owner turned off (review UI)
RESUME = portfolio.RESUME_TEX
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
# Last month of each term, used for 'Graduate by <term> <year>'.
TERM_END = {'winter': 4, 'spring': 6, 'summer': 8, 'fall': 12, 'autumn': 12}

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
GRAD_ONLY = re.compile(r'(pursuing|enrolled in|currently in|student in)\s+(a |an )?(master\'?s|masters|ms|ph\.?d|doctoral|graduate)', re.I)
US_SCHOOL = re.compile(r'(enrolled|pursuing)[^.]{0,60}(academic|degree|study)\s+(program|programme)[^.]{0,40}(physically )?(located )?in the (u\.?s\.?|united states)|(enrolled|enrollment|pursuing|attending|student)[^.]{0,80}(college|university|school|degree program|institution)[^.]{0,40}\b(located )?in the (u\.?s\.?|united states)\b|'
                       r'(u\.?s\.?|united states)[- ](based )?(accredited )?(college|university|institution|school)', re.I)
UNDERGRAD = re.compile(r'bachelor|undergrad|\bbs\b|\bb\.s\.|\bbsc\b', re.I)
# Hedged wording ('may require', 'preferred', 'a plus') is not a hard requirement: leave those to the subagent.
HEDGE = re.compile(r'\bmay\b|\bmight\b|\bpreferred\b|\ba plus\b|\bnice to have\b|\bsome positions\b|\bcertain positions\b', re.I)


def hard(rx, texts):
    return next((t for t in texts if rx.search(t) and not HEDGE.search(t)), None)


def norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def same_company(a, b):
    """'textron' and 'textron aviation' are the same company; 'meta' and 'metabase' are not."""
    return bool(a and b) and (a == b or a.startswith(b + ' ') or b.startswith(a + ' '))


def url_key(u):
    return (u or '').strip().lower().split('#')[0].split('?')[0].rstrip('/')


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
JR_GAP = 1.5                  # seconds between the starts of two Jobright requests, whichever thread makes them


def fetch_jobright(url):
    m = re.search(r'jobright\.ai/jobs/info/([0-9a-f]{24})', url)
    if not m:
        return None, None
    if m.group(1) in _jr_cache:
        return _jr_cache[m.group(1)]
    html, nd = '', None
    for wait in (0, 5, 20):  # Jobright starts returning empty pages after ~30 quick requests; back off and retry
        if wait:
            time.sleep(wait)
        with _jr_lock:
            time.sleep(max(0.0, _jr_last[0] + JR_GAP - time.monotonic()))
            html = subprocess.run(['curl', '-sL', '-A', 'Mozilla/5.0', '-m', '40', 'https://jobright.ai/jobs/info/' + m.group(1)],
                                  capture_output=True, text=True).stdout
            _jr_last[0] = time.monotonic()
        nd = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if nd:
            break
    if not nd:
        return {}, html
    try:
        _jr_cache[m.group(1)] = (json.loads(nd.group(1))['props']['pageProps']['dataSource']['jobResult'], html)
        return _jr_cache[m.group(1)]
    except Exception:
        return {}, html


def texts_of(jr):
    q = jr.get('qualifications') or {}
    t = list(q.get('mustHave') or []) + list(q.get('preferredHave') or [])
    dq = jr.get('detailQualifications')
    if isinstance(dq, list):
        t += dq
    t += list(jr.get('coreResponsibilities') or [])
    t.append(jr.get('jobSummary') or '')
    return [re.sub(r'\s+', ' ', str(x)).strip() for x in t if x]


def decide(row, jr, html, grad):
    """Return (verdict, reason)."""
    if jr is None:
        return 'UNSCREENED', 'not a Jobright listing'
    if not jr:
        return 'UNSCREENED', 'Jobright page had no listing data'
    us = row['country'].upper() == 'US'
    title = jr.get('jobTitle') or row['title']
    texts = texts_of(jr)
    if jr.get('isDeleted') or re.search(r'this job has closed|no longer accepting applications', html or '', re.I):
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


def screen_row(row, grad=None):
    """Run the rules on one queue row (Jobright rows are fetched, others pass): (verdict, reason)."""
    if row['source'] == 'reapply':  # the owner chose to retry it: never screened out
        return 'OK', 'reapply requested by the owner'
    jr, html = fetch_jobright(row['url'])
    return decide(row, jr, html, grad if grad is not None else resume_grad())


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
        print('WARNING: no "Expected graduation (default)" line in %s; GRAD_DATE check is off' % portfolio.PROFILE)
    by_url, _ = records()
    roles = applied_roles()
    skipped = []
    for row in read_queue(a.queue):
        if done_already(row, by_url, roles):
            continue
        verdict, reason = screen_row(row, grad)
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



def remaining(a):
    since = a.since or (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=12)).strftime('%Y-%m-%dT%H:%M:%SZ')
    by_url, rows = records()
    roles = applied_roles()
    done_co = {co for ts, co in rows if ts >= since}
    out, cap = [], []
    for row in read_queue(a.queue):
        if done_already(row, by_url, roles):
            continue
        co = norm(row['company'])
        if any(same_company(co, d) for d in done_co):
            cap.append(row)
            continue
        done_co.add(co)  # one per company: later rows of the same company wait for the next run
        out.append(row)
    return out, cap


def fmt(row):
    return '\t'.join(str(row[k]) for k in ('idx', 'country', 'company', 'title', 'location', 'url', 'uk', 'rk'))


def cmd_next(a):
    out, _ = remaining(a)
    if not out:
        print('NONE: every queue row is recorded or capped (one per company)')
        return
    for row in out[:a.n]:
        print(fmt(row))


def cmd_remaining(a):
    out, cap = remaining(a)
    for row in out:
        print(fmt(row))
    for row in cap:
        print('CAPPED\t%d\t%s (company already handled this run)' % (row['idx'], row['company']))
    print('remaining=%d capped=%d' % (len(out), len(cap)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('screen'); p.add_argument('--queue', default=QUEUE); p.add_argument('--dry-run', action='store_true')
    p.add_argument('--run-log'); p.set_defaults(fn=cmd_screen)
    for name, fn in (('next', cmd_next), ('remaining', cmd_remaining)):
        p = sub.add_parser(name); p.add_argument('--queue', default=QUEUE); p.add_argument('--since')
        p.add_argument('-n', type=int, default=1); p.set_defaults(fn=fn)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
