#!/usr/bin/env python3
"""Write job records safely. Standard library only. Takes the lock itself, so never wrap it in flock.

  record.py write STATUS --url-key URL --role-key KEY [--attempts N] [--reason TEXT]
                  [--company C --role R --listing-url URL]      (for APPLIED: also adds the applied_jobs.txt line)
                  [--run-log FILE --listing TEXT --fields-fixed a,b]   (also adds one JSON line to that run log)
                  [--detail TEXT --debug-dir DIR --step TEXT]   (debugging info: goes only into the run log line, never into attempted_jobs.txt)
  record.py has --url-key URL      print the newest status recorded for that URL key, or 'none'

STATUS is PENDING, APPLIED, INELIGIBLE, BLOCKED, FAILED or UNCONFIRMED.
  INELIGIBLE  the posting rules the applicant out (closed, citizenship, clearance, degree level, graduation date); never retried (attempts 2)
  BLOCKED     a fact the profile lacks, or a question that must not be guessed; waits for the owner to add it (attempts 2)
  FAILED      a tool, site or account problem: errors, no email code, CAPTCHA (reason starts 'CAPTCHA': the owner applies by hand)
  UNCONFIRMED submitted, no confirmation seen
The URL key must be a real URL (http...). The tool lowercases it, drops the query string, fragment and trailing slash,
so pass the listing URL you were given. It refuses any other kind of key. This is what keeps the dedupe working.
The role key is company|title|location, lowercased with punctuation removed.
The same URL key with the same STATUS within 15 minutes is treated as a duplicate and not written twice.
Line formats:
  attempted_jobs.txt  ISO time | URL key | role key | STATUS | attempts | reason
  applied_jobs.txt    ISO time | company | role | listing URL | URL key | role key
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get('JOB_APPS_DATA_DIR') or os.path.join(HERE, 'data')
LOCK = os.environ.get('JOB_APPS_LOCK') or '/home/hermes/.jobs.lock'
STATUSES = ('PENDING', 'APPLIED', 'FAILED', 'BLOCKED', 'INELIGIBLE', 'UNCONFIRMED')
DUP_MINUTES = 15


def clean(s):
    return re.sub(r'\s*[\r\n|]+\s*', ' ', s or '').strip()


def url_key(u):
    u = (u or '').strip().lower().split('#')[0].split('?')[0].rstrip('/')
    if not re.match(r'^https?://[^\s/]+', u):
        raise SystemExit('ERROR: the URL key must be a full http(s) URL, got %r. Use the listing URL you were given.' % (u[:60],))
    m = re.match(r'^https?://(www\.)?jobright\.ai/jobs/info/([^/]*)$', u)
    if m and not re.match(r'^[0-9a-f]{24}$', m.group(2)):
        raise SystemExit('ERROR: Jobright listing ids are 24 hex characters; %r has %d. The URL key was cut or changed: '
                         'copy the exact listing URL from your task context.' % (m.group(2), len(m.group(2))))
    return u


def role_key(s):
    s = re.sub(r'[^a-z0-9| ]+', '', (s or '').lower())
    s = re.sub(r'\s*\|\s*', '|', s)
    return re.sub(r'\s+', ' ', s).strip()


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_ts(s):
    try:
        return datetime.datetime.strptime(s.strip(), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)
    except Exception:
        return None


class Locked:
    def __enter__(self):
        self.f = open(LOCK, 'a')
        end = time.time() + 30
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() > end:
                    raise SystemExit('ERROR: the records lock was held for 30 seconds; try again')
                time.sleep(0.5)

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def read_lines(path):
    try:
        return open(path, encoding='utf-8', errors='ignore').read().splitlines()
    except FileNotFoundError:
        return []


def newest_for(key):
    last = None
    for line in read_lines(os.path.join(DATA, 'attempted_jobs.txt')):
        p = [x.strip() for x in line.split(' | ')]
        if len(p) >= 6 and p[1].lower().split('?')[0].rstrip('/') == key:
            last = p
    return last


def cmd_has(a):
    last = newest_for(url_key(a.url_key))
    print('none' if not last else '%s attempts=%s at %s' % (last[3], last[4] if len(last) > 4 else '?', last[0]))


def cmd_write(a):
    status = a.status.upper()
    if status not in STATUSES:
        raise SystemExit('ERROR: STATUS must be one of ' + ', '.join(STATUSES))
    key = url_key(a.url_key)
    rk = role_key(a.role_key)
    if not rk:
        raise SystemExit('ERROR: --role-key is required (company|title|location)')
    reason = clean(a.reason)
    dd = clean(a.debug_dir)
    if dd and not os.path.isdir(os.path.expanduser(dd)):
        raise SystemExit('ERROR: --debug-dir %r is not a folder. Pass the exact folder diagnose.py printed (or leave it out); '
                         'nothing was recorded.' % dd[:80])
    with Locked():
        last = newest_for(key)
        if last and last[3] == status:
            t = parse_ts(last[0])
            if t and (now() - t).total_seconds() < DUP_MINUTES * 60:
                print('already recorded: %s for this URL key %s ago; nothing added' % (status, str(now() - t).split('.')[0]))
                return
        ts = now().strftime('%Y-%m-%dT%H:%M:%SZ')
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, 'attempted_jobs.txt'), 'a', encoding='utf-8') as f:
            f.write('%s | %s | %s | %s | %d | %s\n' % (ts, key, rk, status, a.attempts, reason))
        print('recorded %s (attempts %d) in attempted_jobs.txt' % (status, a.attempts))
        if status != 'PENDING' and not reason.lower().startswith('prescreen'):
            try:
                sys.path.insert(0, HERE)
                import metrics
                metrics.log('listing', status == 'APPLIED', status=status, why=reason[:80], listing=key)
            except Exception:
                pass
        if status != 'PENDING':
            try:
                sys.path.insert(0, HERE)
                import answers
                c = answers.current()
                if c and url_key(c['url']) == key:  # only into this listing's own answers file
                    answers.log('outcome', status=status, reason=reason[:300], attempts=a.attempts)
            except (Exception, SystemExit):
                pass
        aid = None
        if status != 'PENDING':
            try:
                sys.path.insert(0, HERE)
                import attempt
                aid = attempt.finish(key, status, reason, a.attempts, clean(a.step), (a.detail or '').strip()[:3000],
                                     clean(a.debug_dir), [x.strip() for x in (a.fields_fixed or '').split(',') if x.strip()],
                                     clean(a.listing_url), a.run_log or '', clean(a.listing), rk, clean(a.company), clean(a.role))
                import reapply
                reapply.done(key, aid or '', locked=True)  # an owner's reapply request is used up by this try
            except (Exception, SystemExit):
                pass
        if status == 'APPLIED':
            have = [l for l in read_lines(os.path.join(DATA, 'applied_jobs.txt')) if len(l.split(' | ')) >= 5 and l.split(' | ')[4].strip() == key]
            if have:
                print('applied_jobs.txt already has this listing; not duplicated')
            else:
                with open(os.path.join(DATA, 'applied_jobs.txt'), 'a', encoding='utf-8') as f:
                    f.write('%s | %s | %s | %s | %s | %s\n' % (ts, clean(a.company), clean(a.role), clean(a.listing_url) or key, key, rk))
                print('recorded in applied_jobs.txt')
        if a.run_log:
            rl = a.run_log if os.path.isabs(a.run_log) else os.path.join('/home/hermes/run_logs', a.run_log)
            os.makedirs(os.path.dirname(rl), exist_ok=True)
            with open(rl, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'listing': clean(a.listing) or rk, 'keys': {'url': key, 'role': rk}, 'status': status,
                                    'reason': reason, 'fields_fixed': [x for x in (a.fields_fixed or '').split(',') if x.strip()],
                                    'step': clean(a.step), 'detail': (a.detail or '').strip()[:3000], 'debug_dir': clean(a.debug_dir),
                                    'attempt': aid or ''}) + '\n')
            print('added a line to the run log')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('write')
    p.add_argument('status')
    p.add_argument('--url-key', required=True)
    p.add_argument('--role-key', required=True)
    p.add_argument('--attempts', type=int, default=1)
    p.add_argument('--reason', default='')
    p.add_argument('--company', default='')
    p.add_argument('--role', default='')
    p.add_argument('--listing-url', default='')
    p.add_argument('--run-log')
    p.add_argument('--listing', default='')
    p.add_argument('--fields-fixed', default='')
    p.add_argument('--detail', default='')
    p.add_argument('--debug-dir', default='')
    p.add_argument('--step', default='')
    p.set_defaults(fn=cmd_write)
    p = sub.add_parser('has')
    p.add_argument('--url-key', required=True)
    p.set_defaults(fn=cmd_has)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
