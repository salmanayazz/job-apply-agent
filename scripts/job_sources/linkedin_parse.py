#!/usr/bin/env python3
"""List recent LinkedIn internship postings from LinkedIn's public (signed-out) job search, over curl.

Usage: linkedin_parse.py COUNTRY [MAX_HOURS] [--keywords "software intern"] [--all-titles] [--max-minutes 12]
  COUNTRY = ca, us or all; MAX_HOURS default 24.
Output (tab separated, same columns as jobright_parse.py):
  company, title, location, work_model, posted_utc, age_hours, apply_url, snippet
apply_url is the LinkedIn job page (https://www.linkedin.com/jobs/view/<id>/). Signed out, LinkedIn never shows the
employer's link, so the application subagent opens that page in the agent browser, which is signed in to LinkedIn,
and presses Apply to reach the employer's own site.

The list is read signed out on purpose: nothing here uses the owner's LinkedIn account, so listing reads cannot get
it restricted. Per posting it also reads the public detail page and drops the ones whose only apply route is
LinkedIn's own Easy Apply form (no employer form to fill) and the ones no longer accepting applications.
Internship or co-op titles only, and software ones (the same filter as listing_filter.py) unless --all-titles;
one row per company and title (LinkedIn lists a role once per city; the most recent is kept); that also keeps the number of
detail reads, and so LinkedIn's rate limit (HTTP 429), down. 429s are retried with backoff; a source that still
fails is reported on stderr. Detail reads stop at --max-minutes (default 12) or when LinkedIn keeps refusing them
after every retry; the postings not yet checked are still printed (unchecked, so the subagent may meet an Easy Apply
page). Progress goes to stderr as it runs. Exit 2 when nothing could be read at all.
Ages come from the card's "N hours ago" text (LinkedIn gives no exact time); a card without one is skipped.
"""
import datetime
import html
import os
import re
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

UA = 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0'
SEARCH = 'https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search'
DETAIL = 'https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/'
VIEW = 'https://www.linkedin.com/jobs/view/%s/'
LOCATIONS = {'ca': 'Canada', 'us': 'United States'}
MAX_PAGES = 25          # 10 cards a page; LinkedIn's guest search stops near 1000 anyway
PAUSE = 1.5             # seconds between search pages
DETAIL_PAUSE = 4        # seconds between detail reads; LinkedIn throttles these sooner
BACKOFF = (5, 15, 30)

# Same title filter as listing_filter.py (kept in step by hand: this parser runs on its own, without the records).
SWE_RE = re.compile(r'software|\bswe\b|backend|back-end|front-?end|full.?stack|platform|infra|devops|'
                    r'\bsre\b|site reliability|reliability|devtool|dev tools|developer experience', re.I)
# LinkedIn's internship filter (f_JT=I) is loose, mostly outside the US: full-time and new-grad jobs come through.
INTERN_RE = re.compile(r'\bintern(s|ships?)?\b|\bco-?op\b|\bwork term\b|\bplacement\b|\bapprentice', re.I)
EDU_RE = re.compile(r'graduat|enrol|degree|bachelor|master|ph\.?d|class of|returning to school|final year|'
                    r'citizen|clearance|sponsor', re.I)


def fetch(url, params=None, log=None):
    """GET with curl; returns (status, body). Retries 429 and network errors with backoff."""
    args = ['curl', '-sL', '-A', UA, '-m', '40', '-w', '\n%{http_code}', '--get', url]
    for k, v in (params or {}).items():
        args += ['--data-urlencode', '%s=%s' % (k, v)]
    for i, wait in enumerate((0,) + BACKOFF):
        if wait:
            time.sleep(wait)
        r = subprocess.run(args, capture_output=True, text=True)
        body, _, code = r.stdout.rpartition('\n')
        code = int(code) if code.isdigit() else 0
        if code == 200:
            return code, body
        if code not in (0, 429, 500, 502, 503, 999):
            return code, body
        if log is not None:
            log.append('HTTP %s on %s, retry %d' % (code or 'error', url.rsplit('/', 1)[-1][:40], i + 1))
    return code, ''


def text(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


def age_hours(rel):
    """'5 hours ago' -> 5.0; None when it gives no age in minutes, hours or days."""
    m = re.search(r'(\d+)\s*(second|minute|hour|day|week|month)s?\s+ago', rel or '', re.I)
    if not m:
        return 0.0 if re.search(r'just now|moments? ago', rel or '', re.I) else None
    n, unit = int(m.group(1)), m.group(2).lower()
    return n * {'second': 1 / 3600, 'minute': 1 / 60, 'hour': 1, 'day': 24, 'week': 168, 'month': 720}[unit]


def parse_cards(page):
    """Search result HTML -> list of dicts (id, company, title, location, age)."""
    out = []
    for li in page.split('<li')[1:]:
        jid = re.search(r'urn:li:jobPosting:(\d+)', li)
        if not jid:
            continue
        title = re.search(r'base-search-card__title[^>]*>(.*?)</h3>', li, re.S)
        sub = re.search(r'base-search-card__subtitle[^>]*>(.*?)</h4>', li, re.S)
        loc = re.search(r'job-search-card__location[^>]*>(.*?)</span>', li, re.S)
        tm = re.search(r'<time[^>]*>(.*?)</time>', li, re.S)
        out.append(dict(id=jid.group(1), title=text(title.group(1)) if title else '',
                        company=text(sub.group(1)) if sub else '', location=text(loc.group(1)) if loc else '',
                        age=age_hours(text(tm.group(1))) if tm else None))
    return out


def parse_detail(page):
    """Detail HTML -> (apply_kind, closed, snippet). apply_kind: offsite (employer site), easy (LinkedIn's own
    form only) or unknown."""
    if re.search(r'apply-link-offsite|offsite-apply-icon', page):
        kind = 'offsite'
    elif re.search(r'apply-link-onsite|easy-apply|Easy Apply', page):
        kind = 'easy'
    else:
        kind = 'unknown'
    closed = bool(re.search(r'No longer accepting applications', page, re.I))
    crit = [text(c) for c in re.findall(r'description__job-criteria-text[^>]*>(.*?)</span>', page, re.S)]
    desc = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', page, re.S)
    sents = []
    if desc:
        body = re.sub(r'<(br|/?p|/?li|/?ul|/?div|/?h\d)\b[^>]*>', ' \x00 ', desc.group(1))  # block ends
        for part in text(body).split('\x00'):
            # sentence ends after a lowercase letter or digit only, so "U.S. citizen" stays whole
            for s in re.split(r'(?<=[a-z0-9)][.!?])\s+(?=[A-Z])', part):
                s = s.strip(' .;')
                if EDU_RE.search(s) and len(s) > 15 and s not in sents:
                    sents.append(s)
    snippet = '; '.join([' / '.join(c for c in crit[:2] if c)] + sents[:3]).strip('; ')
    return kind, closed, snippet[:400]


def work_model(loc):
    return 'Remote' if re.search(r'\bremote\b', loc, re.I) else ''


def main(argv):
    pos = [a for a in argv if not a.startswith('--')]
    if not pos or pos[0] not in ('ca', 'us', 'all'):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 1
    country = pos[0]
    max_h = float(pos[1]) if len(pos) > 1 else 24.0
    keywords = argv[argv.index('--keywords') + 1] if '--keywords' in argv else 'software intern'
    all_titles = '--all-titles' in argv
    deadline = time.time() + 60 * float(argv[argv.index('--max-minutes') + 1] if '--max-minutes' in argv else 12)
    say = lambda m: print(m, file=sys.stderr, flush=True)
    now = datetime.datetime.now(datetime.timezone.utc)
    log, cards, read_any = [], {}, False
    for cc in (('ca', 'us') if country == 'all' else (country,)):
        for page_no in range(MAX_PAGES):
            code, page = fetch(SEARCH, {'keywords': keywords, 'location': LOCATIONS[cc],
                                        'f_TPR': 'r%d' % int(max_h * 3600), 'f_JT': 'I', 'start': page_no * 10}, log)
            if code != 200:
                log.append('%s search stopped at page %d (HTTP %s)' % (cc, page_no, code))
                break
            read_any = True
            got = parse_cards(page)
            if not got:
                break
            for c in got:
                cards.setdefault(c['id'], c)
            say('%s page %d: %d cards (%d so far)' % (cc, page_no, len(got), len(cards)))
            time.sleep(PAUSE)
    stats = dict(listed=len(cards), no_age=0, too_old=0, not_intern=0, not_swe=0, same_role=0, easy_apply=0, closed=0, detail_failed=0,
                 unchecked=0, kept=0)
    checking, roles = True, set()
    for c in sorted(cards.values(), key=lambda c: (c['age'] is None, c['age'] or 0)):  # newest first
        if c['age'] is None:
            stats['no_age'] += 1
            continue
        if c['age'] > max_h:
            stats['too_old'] += 1
            continue
        if not INTERN_RE.search(c['title']):
            stats['not_intern'] += 1
            continue
        if not all_titles and not SWE_RE.search(c['title']):
            stats['not_swe'] += 1
            continue
        role = (re.sub(r'[^a-z0-9]', '', c['company'].lower()), re.sub(r'[^a-z0-9]', '', c['title'].lower()))
        if role in roles:
            stats['same_role'] += 1
            continue
        roles.add(role)
        if checking and time.time() > deadline:
            checking = False
            log.append('time limit reached: the remaining postings are printed unchecked')
        if checking:
            code, page = fetch(DETAIL + c['id'], log=log)
            time.sleep(DETAIL_PAUSE)
            if code != 200:
                stats['detail_failed'] += 1  # kept: the subagent sees the page itself
                if code in (0, 429, 999):
                    checking = False  # still refused after every retry: stop asking, LinkedIn is throttling
                    log.append('detail reads refused (HTTP %s): the remaining postings are printed unchecked' % code)
        else:
            code, page = 0, ''
            stats['unchecked'] += 1
        kind, closed, snippet = parse_detail(page) if code == 200 else ('unknown', False, '')
        if kind == 'easy':
            stats['easy_apply'] += 1
            continue
        if closed:
            stats['closed'] += 1
            continue
        posted = (now - datetime.timedelta(hours=c['age'])).strftime('%Y-%m-%dT%H:%MZ')
        cols = [c['company'], c['title'], c['location'], work_model(c['location']), posted, '%.1f' % c['age'],
                VIEW % c['id'], snippet]
        print('\t'.join(x.replace('\t', ' ').replace('\n', ' ') for x in cols), flush=True)
        stats['kept'] += 1
        say('%s: %s - %s (%s)' % (kind, c['company'], c['title'], c['location']))
    for line in log[-15:]:
        print('note: ' + line, file=sys.stderr)
    print('linkedin %s: %s' % (country, ' '.join('%s=%d' % kv for kv in stats.items())), file=sys.stderr)
    return 0 if read_any else 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
