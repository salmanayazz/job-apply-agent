#!/usr/bin/env python3
"""Owner requests to try a listing again (the review UI's Reapply button). Standard library only.

  reapply.py add --url-key URL --role-key "company|title|location" --company C --title T [--location L]
                 [--country CANADA|US] [--listing-url URL] [--note TEXT] [--from-attempt ID]
  reapply.py cancel --url-key URL
  reapply.py pending          print the pending requests as queue rows (tab separated, the queue.tsv format, source 'reapply')
  reapply.py list             every request with its state (JSON lines)

Nothing in the records is deleted. A pending request makes screen_queue.py ignore the listing's records older than the
request, put the listing at the front of the queue, and skip its automatic prescreen (the owner already decided).
The listing's next final record (record.py write, any status but PENDING) marks the request done, so one click gives
one new try. Kept in data/reapply.jsonl, one event per line, under the records lock.
"""
import argparse
import datetime
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
PATH = os.path.join(DATA, 'reapply.jsonl')


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def ukey(u):
    return (u or '').strip().lower().split('#')[0].split('?')[0].rstrip('/')


def _events():
    out = []
    try:
        for line in open(PATH, encoding='utf-8', errors='ignore'):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except FileNotFoundError:
        pass
    return out


def state():
    """url key -> newest request (the add event, plus 'state': pending|cancelled|done and done/cancel details)."""
    by = {}
    for e in _events():
        k = e.get('url_key')
        if not k:
            continue
        if e.get('event') == 'add':
            by[k] = dict(e, state='pending')
        elif k in by and by[k]['state'] == 'pending' and e.get('event') in ('cancel', 'done'):
            by[k].update(state='cancelled' if e['event'] == 'cancel' else 'done', closed_at=e.get('ts'),
                         attempt=e.get('attempt') or '')
    return by


def pending():
    return {k: r for k, r in state().items() if r['state'] == 'pending'}


def _append(ev, locked):
    os.makedirs(DATA, exist_ok=True)
    line = (json.dumps(ev, ensure_ascii=False) + '\n').encode()

    def write():
        fd = os.open(PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    if locked:
        write()
    else:
        import record
        with record.Locked():
            write()


def add(url_key, role_key, company, title, location='', country='', listing_url='', note='', from_attempt='', locked=False):
    k = ukey(url_key)
    if not k.startswith('http'):
        raise ValueError('the url key must be the listing URL (http...), got %r' % url_key[:60])
    cur = pending().get(k)
    if cur:
        return cur
    if not country:
        import attempt
        country = attempt.country_of(location) if location else 'US'
    ev = {'ts': now(), 'event': 'add', 'url_key': k, 'role_key': role_key, 'company': company, 'title': title,
          'location': location, 'country': country.upper(), 'listing_url': listing_url or k, 'note': note,
          'from_attempt': from_attempt}
    _append(ev, locked)
    return dict(ev, state='pending')


def cancel(url_key, locked=False):
    k = ukey(url_key)
    if k not in pending():
        return False
    _append({'ts': now(), 'event': 'cancel', 'url_key': k}, locked)
    return True


def done(url_key, attempt_id='', locked=False):
    """Mark the pending request for this key done. Called by record.py (inside its lock). Never raises."""
    try:
        k = ukey(url_key)
        if k in pending():
            _append({'ts': now(), 'event': 'done', 'url_key': k, 'attempt': attempt_id or ''}, locked)
            return True
    except Exception:
        pass
    return False


def queue_rows():
    """Pending requests as screen_queue.read_queue rows, oldest request first."""
    out = []
    for k, r in sorted(pending().items(), key=lambda kv: kv[1]['ts']):
        out.append(dict(idx=0, country=r.get('country') or 'US', company=r.get('company', ''), title=r.get('title', ''),
                        location=r.get('location', ''), url=r.get('listing_url') or k, posted=r['ts'], source='reapply',
                        uk=k, rk=r.get('role_key', ''), requested_at=r['ts']))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('add')
    for f in ('--url-key', '--role-key', '--company', '--title'):
        p.add_argument(f, required=True)
    for f in ('--location', '--country', '--listing-url', '--note', '--from-attempt'):
        p.add_argument(f, default='')
    p = sub.add_parser('cancel'); p.add_argument('--url-key', required=True)
    sub.add_parser('pending')
    sub.add_parser('list')
    a = ap.parse_args()
    if a.cmd == 'add':
        r = add(a.url_key, a.role_key, a.company, a.title, a.location, a.country, a.listing_url, a.note, a.from_attempt)
        print('reapply pending since %s: %s - %s' % (r['ts'], r['company'], r['title']))
    elif a.cmd == 'cancel':
        print('cancelled' if cancel(a.url_key) else 'no pending request for that key')
    elif a.cmd == 'pending':
        rows = queue_rows()
        for r in rows:
            print('\t'.join(str(r[k]) for k in ('idx', 'country', 'company', 'title', 'location', 'url', 'posted', 'source', 'uk', 'rk')))
        print('pending=%d' % len(rows))
    else:
        for r in state().values():
            print(json.dumps(r, ensure_ascii=False))


if __name__ == '__main__':
    main()
