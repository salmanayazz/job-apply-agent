#!/usr/bin/env python3
"""Success AND failure event log, so error rates per area are measurable. Standard library only; never raises.

  metrics.py log AREA ok|fail [--host H] [--detail TEXT] [--listing URL]   one event (agents call this for steps no script logs itself)
  metrics.py summary [--since HOURS]                                       per-area counts, rate, and the most common failure details

AREA examples: otp, simplify, dropdown, upload, type, signin, account_create, workday_signup, captcha, submit, screen.
Scripts (gmail_otp, simplify_autofill, cdp_act dropdown/upload/type, record) log by themselves.
Events go to ~/run_logs/events.jsonl, one JSON line each, appended with O_APPEND (safe for parallel agents).
No secrets, passwords, codes or email addresses are ever written: callers pass counts and labels only.
"""
import argparse
import collections
import datetime
import json
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

PATH = os.environ.get('JOB_APPS_EVENTS') or os.path.join(config.RUN_LOGS, 'events.jsonl')


def log(area, ok, **fields):
    try:
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        rec = {'ts': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'area': area, 'ok': bool(ok)}
        rec.update({k: (str(v)[:200] if not isinstance(v, (int, float, bool)) else v) for k, v in fields.items() if v not in (None, '')})
        fd = os.open(PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (json.dumps(rec) + '\n').encode())
        finally:
            os.close(fd)
    except Exception:
        pass


def load(since_hours=None):
    out = []
    cutoff = time.time() - since_hours * 3600 if since_hours else 0
    try:
        for line in open(PATH):
            try:
                r = json.loads(line)
                t = datetime.datetime.strptime(r['ts'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).timestamp()
            except Exception:
                continue
            if t >= cutoff:
                out.append(r)
    except FileNotFoundError:
        pass
    return out


def summary(since_hours=None):
    ev = load(since_hours)
    if not ev:
        print('no events recorded yet (%s)' % PATH)
        return
    by = collections.defaultdict(list)
    for r in ev:
        by[r['area']].append(r)
    print('%-16s %5s %5s %6s  top failure details' % ('area', 'ok', 'fail', 'rate'))
    for area, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        ok = sum(1 for r in rs if r['ok'])
        bad = len(rs) - ok
        why = collections.Counter((r.get('why') or r.get('detail') or r.get('host') or '?')[:50] for r in rs if not r['ok'])
        print('%-16s %5d %5d %5.0f%%  %s' % (area, ok, bad, 100.0 * ok / len(rs), '; '.join('%s x%d' % kv for kv in why.most_common(3))))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    l = sub.add_parser('log')
    l.add_argument('area')
    l.add_argument('result', choices=['ok', 'fail'])
    l.add_argument('--host')
    l.add_argument('--detail')
    l.add_argument('--listing')
    s = sub.add_parser('summary')
    s.add_argument('--since', type=float)
    a = ap.parse_args()
    if a.cmd == 'log':
        log(a.area, a.result == 'ok', host=a.host, detail=a.detail, listing=a.listing)
        print('logged %s %s' % (a.area, a.result))
    else:
        summary(a.since)


if __name__ == '__main__':
    main()
