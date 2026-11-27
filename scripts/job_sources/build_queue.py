#!/usr/bin/env python3
"""Build <scratch>/queue.tsv (config.SCRATCH) from the source TSVs (stdlib only).

Columns: idx country company title location url posted source url_key role_key
"""
import datetime
import os
import re
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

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


def record_status(uk):
    r = subprocess.run(['python3', config.script('record.py'), 'has', '--url-key', uk],
                       capture_output=True, text=True, timeout=60)
    return r.stdout.strip() or 'none'


def main():
    now = datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime('%Y-%m-%dT%H:%MZ')
    applied_roles = applied_role_keys()
    rows = []

    # Source 1: Simplify README (parser already limited to 0d); cols company role location url age flags
    for r in read_tsv(os.path.join(SCR, 'simplify_readme.tsv')):
        r = r + [''] * (6 - len(r))
        company, title, loc, url, age, flags = r[:6]
        if re.search(r'closed|no-sponsorship|us-citizenship', flags):
            continue
        rows.append(dict(src='simplify', company=company, title=title, loc=loc, url=url, posted=stamp))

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

    stats = {}

    def count(k):
        stats[k] = stats.get(k, 0) + 1

    keep = []
    seen_roles = set()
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
        st = record_status(uk)
        if st != 'none':
            count('has-record:' + st)
            continue
        seen_roles.add(rk)
        x.update(country='CANADA' if (CA_LOC_RE.search(loc) or x['src'] == 'jobright-ca') else 'US', uk=uk, rk=rk)
        keep.append(x)

    def ts(s):
        for fmt in ('%Y-%m-%dT%H:%MZ', '%Y-%m-%dT%H:%M:%SZ'):
            try:
                return datetime.datetime.strptime(s, fmt).timestamp()
            except ValueError:
                pass
        return 0.0

    keep.sort(key=lambda d: (d['country'] != 'CANADA', -ts(d['posted'])))
    with open(OUT, 'w', encoding='utf-8') as f:
        for i, x in enumerate(keep, 1):
            cols = [i, x['country'], x['company'], x['title'], x['loc'], x['url'], x['posted'],
                    x['src'], x['uk'], x['rk']]
            f.write('\t'.join(str(c).replace('\t', ' ') for c in cols) + '\n')

    print('queue_rows=%d CANADA=%d US=%d' % (len(keep), sum(1 for x in keep if x['country'] == 'CANADA'),
                                             sum(1 for x in keep if x['country'] == 'US')))
    print('skipped=%s' % stats)


if __name__ == '__main__':
    main()
