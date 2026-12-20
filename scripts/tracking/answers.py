#!/usr/bin/env python3
"""What the bot answered on each application, kept for review after the fact.

  answers.py show [MATCH] [--last N]   print the answers of the newest listing (or the newest whose URL or name contains MATCH)
  answers.py list [--last N]           list the listings that have an answers file (newest first)

One file per listing in ~/run_logs/answers/ (JSON lines). Three kinds of line:
  set       a value the agent set with cdp_act.py (type, select, dropdown, check, upload): label, value asked for,
            value the field showed afterwards, page host
  snapshot  every field of a form page as shown just before leaving it (`cdp_dom.py --answers`), whoever filled it
            (the agent, Simplify or the site): label, shown value, required
  outcome   the final record (status and reason) written by record.py
The listing comes from `budget.py start --listing URL --name "Company - role"` (the agent's first command).
Never written: passwords, one-time codes, and fields whose label asks for a password, code, PIN or ID number.
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

DIR = os.environ.get('JOB_APPS_ANSWERS') or os.path.join(config.RUN_LOGS, 'answers')
CURRENT = os.environ.get('JOB_APPS_LISTING') or os.path.join(config.SCRATCH, 'current_listing.json')
HIDE = re.compile(r'password|passcode|pass code|one[- ]time|\botp\b|(verification|security|access|confirmation|sms|email) code|'
                  r'enter (the )?code|^\s*code\s*$|\bpin\b|'
                  r'social security|\bssn\b|social insurance|\bsin\b|passport|licen[cs]e number|bank|routing|account number|cvv|card number', re.I)


def norm(s):
    """Lower case with single spaces."""
    return ' '.join((s or '').lower().split())


def same_answer(shown_text, alts):
    """True if the shown value is one of the wanted answers: equal, or one contains the other as whole words
    ("No" matches "No, I do not", but not "None of the above"; "Yes" never matches "No")."""
    s = norm(shown_text)
    for a in (norm(x) for x in alts):
        if len(a) < 2 and a != s:
            continue
        if s == a:
            return True
        for x, y in ((a, s), (s, a)):
            if len(x) >= 2 and re.search(r'(^|[^\w+])' + re.escape(x) + r'($|[^\w])', y):
                return True
    return False


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def set_current(url, name):
    os.makedirs(os.path.dirname(CURRENT), exist_ok=True)
    c = {'url': url, 'name': name, 'started': now(), 'epoch': time.time()}
    with open(CURRENT, 'w') as f:
        json.dump(c, f)
    return c


def current():
    """The listing being worked on, or None if none was started in the last 2 hours."""
    try:
        c = json.load(open(CURRENT))
        return c if time.time() - c.get('epoch', 0) < 7200 else None
    except Exception:
        return None


def path_for(url, started):
    ident = re.sub(r'[^a-z0-9]+', '-', (url or 'unknown').lower().split('//')[-1])[-60:].strip('-')
    return os.path.join(DIR, '%s_%s.jsonl' % (started.replace(':', '').replace('-', ''), ident))


def masked(label, value):
    return '[not recorded]' if HIDE.search(label or '') else value


def log(kind, **fields):
    """Append one line to the current listing's answers file. Never raises."""
    try:
        c = current() or {'url': 'unknown', 'name': '', 'started': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT00:00:00Z')}
        os.makedirs(DIR, exist_ok=True)
        rec = {'ts': now(), 'kind': kind, 'listing': c['url'], 'name': c.get('name', '')}
        rec.update({k: v for k, v in fields.items() if v not in (None, '')})
        fd = os.open(path_for(c['url'], c['started']), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(rec) + '\n').encode())
        finally:
            os.close(fd)
    except Exception:
        pass


def files():
    return sorted(glob.glob(os.path.join(DIR, '*.jsonl')), reverse=True)


def read(p):
    out = []
    for line in open(p, encoding='utf-8', errors='replace'):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def show(p):
    rows = read(p)
    if not rows:
        return
    print('== %s  %s' % (rows[0].get('name') or '', rows[0].get('listing')))
    for r in rows:
        k = r['kind']
        if k == 'set':
            shown = r.get('shown')
            print('  %s SET  %-45s -> %r%s  [%s %s]' % (r['ts'][11:19], (r.get('label') or '')[:45], r.get('value'),
                  '' if shown in (None, r.get('value')) else ' (field shows %r)' % shown, r.get('cmd'), r.get('host', '')))
        elif k == 'snapshot':
            print('  %s PAGE %s (%s, %d fields)' % (r['ts'][11:19], r.get('title', '')[:60], r.get('host', ''), len(r.get('fields', []))))
            for f in r.get('fields', []):
                print('         %s%-55s = %r' % ('*' if f.get('required') else ' ', (f.get('label') or '')[:55], f.get('value')))
        elif k == 'outcome':
            print('  %s OUTCOME %s: %s' % (r['ts'][11:19], r.get('status'), r.get('reason')))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('show'); s.add_argument('match', nargs='?'); s.add_argument('--last', type=int, default=1)
    l = sub.add_parser('list'); l.add_argument('--last', type=int, default=30)
    a = ap.parse_args()
    fs = files()
    if a.cmd == 'list':
        for p in fs[:a.last]:
            rows = read(p)
            out = next((r for r in reversed(rows) if r['kind'] == 'outcome'), {})
            print('%s | %s | %s | %d answers' % (os.path.basename(p)[:16], (rows[0].get('name') if rows else '')[:50],
                                                 out.get('status', '-'), sum(r['kind'] == 'set' for r in rows)))
        return
    if a.match:
        m = a.match.lower()
        fs = [p for p in fs if any(m in (r.get('listing', '') + ' ' + r.get('name', '')).lower() for r in read(p)[:1])]
    if not fs:
        print('no answers recorded%s' % (' for %r' % a.match if a.match else ''))
        sys.exit(1)
    for p in fs[:a.last]:
        show(p)


if __name__ == '__main__':
    main()
