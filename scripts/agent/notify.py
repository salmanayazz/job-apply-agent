#!/usr/bin/env python3
"""Discord messages: the daily digest, and pings for owner questions and run-wide blockers. Standard library only.

  notify.py digest [--day YYYY-MM-DD] [--print]   build (and send, unless --print) the digest of a day's round
  notify.py ping TEXT                             send one message

The webhook (DISCORD_WEBHOOK) is read at run time from the environment or secrets/notify.env (the older name
job_host.env is still read), and never printed. Messages stay under 1900 characters (split between listings, the group header
repeated); a 429 is retried once. Counts come from the review UI's rounds (ui/store.py), so they match what the UI shows.
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import llm_settings  # noqa: E402  (the owner's timezone)

LIMIT = 1900
USER_AGENT = 'job-apps-pipeline/1.0'
NOTIFY_ENV = ('notify.env', 'job_host.env')  # in config.SECRETS_DIR, first found; holds DISCORD_WEBHOOK
COUNT_ORDER = (('APPLIED', 'applied'), ('FAILED', 'failed'), ('BLOCKED', 'blocked'), ('UNCONFIRMED', 'unconfirmed'),
               ('INELIGIBLE', 'ineligible'), ('SKIPPED', 'skipped'))
GROUPS = (('Applied', ('APPLIED',)), ('Failed', ('FAILED', 'BLOCKED', 'UNCONFIRMED')))


def webhook():
    url = os.environ.get('DISCORD_WEBHOOK', '')
    if url:
        return url
    for name in NOTIFY_ENV:
        try:
            for line in open(os.path.join(config.SECRETS_DIR, name), encoding='utf-8'):
                line = line.strip()
                if line.startswith('export '):
                    line = line[7:]
                if line.startswith('DISCORD_WEBHOOK='):
                    return line.split('=', 1)[1].strip().strip('"\'')
        except OSError:
            continue
    return ''


def _post(url, content):
    """(HTTP status, response body). A transport error is (0, text)."""
    req = urllib.request.Request(url, data=json.dumps({'content': content}).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode(errors='replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors='replace')
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def send_one(content):
    """Send one message: retry once on 429 (after retry_after) and once on any other failure. True when delivered."""
    url = webhook()
    if not url:
        print('notify: no DISCORD_WEBHOOK set; message not sent', file=sys.stderr)
        return False
    for attempt in range(2):
        code, body = _post(url, content)
        if 200 <= code < 300:
            return True
        wait = 2.0
        if code == 429:
            try:
                wait = min(float(json.loads(body).get('retry_after', 2)), 60)
            except (ValueError, AttributeError):
                pass
        print('notify: Discord answered %s' % code, file=sys.stderr)
        if attempt == 0:
            time.sleep(wait)
    return False


def send(messages):
    """Send a text or a list of messages in order. True when every one was delivered."""
    if isinstance(messages, str):
        messages = [messages]
    ok = True
    for m in messages:
        ok = send_one(m) and ok
    return ok


def split_text(text, limit=LIMIT):
    """Split a plain text at line breaks into pieces of at most `limit` characters."""
    out, cur = [], ''
    for line in text.split('\n'):
        line = line[:limit]
        if cur and len(cur) + 1 + len(line) > limit:
            out.append(cur)
            cur = ''
        cur = (cur + '\n' + line) if cur else line
    return out + [cur] if cur else out


def ping(text):
    return send(split_text(text))


def question_ping(q):
    return ping('**Question for you** (%s - %s)\n%s\nAnswer it in the review UI, Questions.' %
                (q.get('company', '?'), q.get('title', '?'), q.get('question', '')))


def blocker_ping(text):
    return ping('**Pipeline blocker**\n' + text)


# ---- the daily digest ----------------------------------------------------------------------------------------------

def _store():
    sys.path.insert(0, os.path.join(config.REPO, 'ui'))
    import store
    return store


def _parse(s):
    try:
        return datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError):
        return None


def digest_messages(day):
    """The digest of one day's round as a list of messages (empty when nothing applied and nothing failed)."""
    store = _store()
    run = llm_settings.run_name(day)
    rnd = next((r for r in store.rounds() if r['run'] == run), None)
    if not rnd:
        return []
    items = store.attempts(run=run)
    groups = [(name, [a for a in items if a['group'] in keys]) for name, keys in GROUPS]
    if not any(g[1] for g in groups):
        return []
    starts = [t for t in (_parse(a.get('started')) for a in items) if t]
    ends = [t for t in (_parse(a.get('finished')) for a in items) if t]
    when = ''
    if starts:
        mins = int((max(ends) - min(starts)).total_seconds() // 60) if ends else 0
        start = min(starts).replace(tzinfo=datetime.timezone.utc).astimezone(llm_settings.local_now().tzinfo)
        when = 'Started %s, took %d min. ' % (start.strftime('%H:%M'), mins)
    counts = ', '.join('%s %d' % (label, rnd['counts'][g]) for g, label in COUNT_ORDER if rnd['counts'].get(g))
    retries = [a for a in items if a.get('on_retry')]
    if retries:
        counts += '\nRetries: %d, rescued %d' % (len(retries), sum(a['group'] == 'APPLIED' for a in retries))
    msgs, cur = [], '**Run %s**\n%s%s' % (run, when, counts)
    for name, rows in groups:
        if not rows:
            continue
        cur += '\n\n## %s (%d)' % (name, len(rows))
        for a in rows:
            bullet = '- **%s** - %s%s' % (a['company'] or '?', a['role'] or '?', ' (%s)' % a['location'] if a['location'] else '')
            if a.get('on_retry') and a['group'] == 'APPLIED':
                bullet += ' (on retry)'
            if name == 'Failed' and a.get('reason'):
                bullet += '\n  Reason: %s' % ' '.join(a['reason'].split())[:160]
            if len(cur) + 1 + len(bullet) > LIMIT:
                msgs.append(cur)
                cur = '## %s (%d, continued)\n%s' % (name, len(rows), bullet)
            else:
                cur += '\n' + bullet
    return msgs + [cur]


def send_digest(day):
    """(delivered, number of messages)."""
    msgs = digest_messages(day)
    return (send(msgs) if msgs else True), len(msgs)


def main(argv):
    if argv[:1] == ['digest']:
        day = argv[argv.index('--day') + 1] if '--day' in argv else llm_settings.today()
        if '--print' in argv:
            print('\n---\n'.join(digest_messages(day)) or 'nothing to report')
            return 0
        ok, n = send_digest(day)
        print('%d message(s) %s' % (n, 'sent' if ok else 'NOT all sent'))
        return 0 if ok else 1
    if argv[:1] == ['ping'] and len(argv) == 2:
        return 0 if ping(argv[1]) else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
