#!/usr/bin/env python3
"""Build <scratch>/queue.tsv (config.SCRATCH) from the source TSVs (stdlib only).

Columns: idx country company title location url posted source url_key role_key
Rows from a source turned off in the review UI (sources.py) are dropped.
"""
import datetime
import os
import re
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import sources  # noqa: E402

SCR = config.SCRATCH
DATA = config.DATA_DIR
OUT = os.path.join(SCR, 'queue.tsv')

SWE_RE = re.compile(r'software|\bswe\b|backend|back-end|front-?end|full.?stack|platform|infra|devops|'
                    r'\bsre\b|site reliability|reliability|devtool|dev tools|developer experience', re.I)
BAD_TITLE_RE = re.compile(r"\b(phd|ph\.d|master'?s|ms or phd)\b|test engineer|\bQA\b", re.I)
CA_LOC_RE = re.compile(r'canada|, ?(ON|BC|QC|AB|NS|MB|SK|NB)\b|ontario|alberta|british columbia|quebec|'
                       r'toronto|vancouver|waterloo|ottawa|montreal|calgary|edmonton|mississauga|'
                       r'kitchener|burnaby|winnipeg|halifax|london, on|london, ontario', re.I)


def url_key(u):
    u = u.strip().lower().split('?')[0].split('#')[0]
    return u.rstrip('/')


def norm(s):
    s = re.sub(r'[^a-z0-9| ]', ' ', s.lower())
    return re.sub(r'\s+', ' ', s).strip()


def role_key(company, title, loc):
    return '%s|%s|%s' % (norm(company), norm(title), norm(loc))


def read_tsv(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.strip() and not line.startswith('#'):
                out.append(line.rstrip('\n').split('\t'))
    return out


def applied_role_keys():
    keys = set()
    p = os.path.join(DATA, 'applied_jobs.txt')
    if os.path.exists(p):
        for line in open(p, encoding='utf-8', errors='replace'):
            parts = [x.strip().lower() for x in line.split('|')]
            if len(parts) >= 6:
                keys.add(parts[5])
    return keys


def handled_company_titles():
    """company|title (no location) of every applied or attempted role. LinkedIn writes locations its own way
    ("Toronto, Ontario, Canada"), so its rows never match another source's full role key; this catches a role
    already handled from another source."""
    out = set()
    for name, col in (('applied_jobs.txt', 5), ('attempted_jobs.txt', 2)):
        p = os.path.join(DATA, name)
        if not os.path.exists(p):
            continue
        for line in open(p, encoding='utf-8', errors='replace'):
            parts = [x.strip() for x in line.split(' | ')]
            if len(parts) > col and parts[col].count('|') >= 1:
                out.add(company_title(*parts[col].split('|')[:2]))
    return out


def company_title(company, title):
    squash = lambda t: re.sub(r'[^a-z0-9]', '', t.lower())  # record keys drop punctuation, norm() spaces it
    return '%s|%s' % (squash(company), squash(title))


def record_status(uk):
    r = subprocess.run(['python3', config.script('record.py'), 'has', '--url-key', uk],
                       capture_output=True, text=True, timeout=60)
    return r.stdout.strip() or 'none'


def main(newest_first=False):
    """Write the queue. newest_first: sort by posted time alone instead of CANADA first."""
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime('%Y-%m-%dT%H:%MZ')
    applied_roles = applied_role_keys()
    rows = []

    # Source 1: Simplify README (the parser limits the ages); cols company role location url age flags; age is in days (0d = today)
    for r in read_tsv(os.path.join(SCR, 'simplify_readme.tsv')):
        r = r + [''] * (6 - len(r))
        company, title, loc, url, age, flags = r[:6]
        if re.search(r'closed|no-sponsorship|us-citizenship', flags):
            continue
        days = re.match(r'(\d+)d$', age.strip())
        posted = (now - datetime.timedelta(days=int(days.group(1)))).strftime('%Y-%m-%dT%H:%MZ') if days else stamp
        rows.append(dict(src='simplify', company=company, title=title, loc=loc, url=url, posted=posted))

    # Source 1b: Simplify issues (same columns, age in hours); empty file means no rows
    for r in read_tsv(os.path.join(SCR, 'simplify_issues.tsv')):
        r = r + [''] * (6 - len(r))
        company, title, loc, url, age, flags = r[:6]
        if re.search(r'closed|no-sponsorship|us-citizenship', flags):
            continue
        rows.append(dict(src='simplify-issue', company=company, title=title, loc=loc, url=url, posted=stamp))

    # Sources 2 and 3: company title location work_model posted_utc age_hours apply_url snippet
    for fname, src in (('jr_ca.tsv', 'jobright-ca'), ('jr_us.tsv', 'jobright-us')):
        for r in read_tsv(os.path.join(SCR, fname)):
            r = r + [''] * (8 - len(r))
            company, title, loc, wm, posted, age, url, _ = r[:8]
            rows.append(dict(src=src, company=company, title=title, loc=loc, url=url, posted=posted))

    # Source 4: discord: company title location work_model posted_utc age_hours apply_url snippet kind
    for r in read_tsv(os.path.join(SCR, 'discord.tsv')):
        r = r + [''] * (9 - len(r))
        company, title, loc, wm, posted, age, url, _, kind = r[:9]
        if kind.strip().lower() != 'intern':
            continue
        rows.append(dict(src='discord', company=company, title=title, loc=loc, url=url, posted=posted))

    # Source 5: linkedin, same columns as Jobright; apply_url is the LinkedIn job page. Last, so that a role
    # another source also lists is queued from that source, whose link does not go through LinkedIn.
    for r in read_tsv(os.path.join(SCR, 'linkedin.tsv')):
        r = r + [''] * (8 - len(r))
        company, title, loc, wm, posted, age, url, _ = r[:8]
        rows.append(dict(src='linkedin', company=company, title=title, loc=loc, url=url, posted=posted))

    stats = {}

    def count(k):
        stats[k] = stats.get(k, 0) + 1

    on = sources.enabled_map()
    for x in rows:
        if not on.get(x['src'], True):
            count('source-off:' + x['src'])
    rows = [x for x in rows if on.get(x['src'], True)]  # turned off in the review UI (sources.py)

    keep = []
    seen_roles = set()
    handled_ct = handled_company_titles()
    seen_ct = set()
    for x in rows:
        title, company, loc, url = x['title'], x['company'], x['loc'], x['url']
        if not url.startswith('http') or not company.strip():
            count('no-link-or-company')
            continue
        if not SWE_RE.search(title) or BAD_TITLE_RE.search(title):
            count('not-swe-or-grad-title')
            continue
        uk = url_key(url)
        rk = role_key(company, title, loc)
        if rk in applied_roles or rk in seen_roles:
            count('dup-role')
            continue
        ct = company_title(company, title)
        if x['src'] == 'linkedin' and (ct in handled_ct or ct in seen_ct):
            count('dup-company-title')
            continue
        st = record_status(uk)
        if st != 'none':
            count('has-record:' + st.split()[0])
            continue
        seen_roles.add(rk)
        seen_ct.add(ct)
        x.update(country='CANADA' if (CA_LOC_RE.search(loc) or x['src'] == 'jobright-ca') else 'US', uk=uk, rk=rk)
        keep.append(x)

    def ts(s):
        for fmt in ('%Y-%m-%dT%H:%MZ', '%Y-%m-%dT%H:%M:%SZ'):
            try:
                return datetime.datetime.strptime(s, fmt).timestamp()
            except ValueError:
                pass
        return 0.0

    keep.sort(key=(lambda d: -ts(d['posted'])) if newest_first else (lambda d: (d['country'] != 'CANADA', -ts(d['posted']))))
    with open(OUT, 'w', encoding='utf-8') as f:
        for i, x in enumerate(keep, 1):
            cols = [i, x['country'], x['company'], x['title'], x['loc'], x['url'], x['posted'],
                    x['src'], x['uk'], x['rk']]
            f.write('\t'.join(str(c).replace('\t', ' ') for c in cols) + '\n')

    print('queue_rows=%d CANADA=%d US=%d' % (len(keep), sum(1 for x in keep if x['country'] == 'CANADA'),
                                             sum(1 for x in keep if x['country'] == 'US')))
    print('skipped=%s' % stats)


if __name__ == '__main__':
    main(newest_first='--newest-first' in sys.argv[1:])
