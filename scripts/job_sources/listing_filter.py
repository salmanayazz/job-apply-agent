#!/usr/bin/env python3
"""Turn the rows the source parsers print into pipeline listings (standard library only).

parse(source, lines) reads one source's columns; keep(rows) drops what the pipeline never applies to: non-software or
graduate-student titles, rows flagged closed / no sponsorship / U.S. citizenship, Discord rows that are not
internships, rows of a source turned off in the review UI, rows without a link or company, and anything already
handled (a record for the URL key, the same role key applied to, a duplicate inside this read, and for LinkedIn rows
the same company and title handled from another source, since LinkedIn writes locations its own way).

A listing is a dict: country company title location url posted source uk (URL key) rk (role key).
"""
import datetime
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import screen_queue  # noqa: E402
import sources  # noqa: E402

SWE_RE = re.compile(r'software|\bswe\b|backend|back-end|front-?end|full.?stack|platform|infra|devops|'
                    r'\bsre\b|site reliability|reliability|devtool|dev tools|developer experience', re.I)
BAD_TITLE_RE = re.compile(r"\b(phd|ph\.d|master'?s|ms or phd)\b|test engineer|\bQA\b", re.I)
CA_LOC_RE = re.compile(r'canada|, ?(ON|BC|QC|AB|NS|MB|SK|NB)\b|ontario|alberta|british columbia|quebec|'
                       r'toronto|vancouver|waterloo|ottawa|montreal|calgary|edmonton|mississauga|'
                       r'kitchener|burnaby|winnipeg|halifax|london, on|london, ontario', re.I)
FLAGGED_RE = re.compile(r'closed|no-sponsorship|us-citizenship')
url_key = screen_queue.url_key


def norm(s):
    s = re.sub(r'[^a-z0-9| ]', ' ', s.lower())
    return re.sub(r'\s+', ' ', s).strip()


def role_key(company, title, loc):
    return '%s|%s|%s' % (norm(company), norm(title), norm(loc))


def company_title(company, title):
    squash = lambda t: re.sub(r'[^a-z0-9]', '', t.lower())  # record keys drop punctuation, norm() spaces it
    return '%s|%s' % (squash(company), squash(title))


def handled_company_titles():
    """company|title (no location) of every applied or attempted role."""
    out = set()
    for name, col in (('applied_jobs.txt', 5), ('attempted_jobs.txt', 2)):
        try:
            lines = open(os.path.join(config.DATA_DIR, name), encoding='utf-8', errors='replace').read().splitlines()
        except OSError:
            continue
        for line in lines:
            parts = [x.strip() for x in line.split(' | ')]
            if len(parts) > col and parts[col].count('|') >= 1:
                out.add(company_title(*parts[col].split('|')[:2]))
    return out


def cols(line, n):
    f = line.rstrip('\n').split('\t')
    return f + [''] * (n - len(f))


def parse(sid, lines, now=None):
    """One source's printed rows as listings without keys or country yet. The column layouts:
    simplify / simplify-issue: company title location url age flags (README age in days, e.g. 0d; issues: hours);
    jobright-ca / jobright-us / linkedin: company title location work_model posted_utc age_hours url snippet;
    discord: the same plus a kind column (only 'intern' rows are kept)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stamp = now.strftime('%Y-%m-%dT%H:%MZ')
    out = []
    for line in lines:
        if not line.strip() or line.startswith('#'):
            continue
        if sid in ('simplify', 'simplify-issue'):
            company, title, loc, url, age, flags = cols(line, 6)[:6]
            if FLAGGED_RE.search(flags):
                continue
            days = re.match(r'(\d+)d$', age.strip()) if sid == 'simplify' else None
            posted = (now - datetime.timedelta(days=int(days.group(1)))).strftime('%Y-%m-%dT%H:%MZ') if days else stamp
        else:
            f = cols(line, 9)
            company, title, loc, posted, url = f[0], f[1], f[2], f[4], f[6]
            if sid == 'discord' and f[8].strip().lower() != 'intern':
                continue
        out.append(dict(source=sid, company=company, title=title, location=loc, url=url, posted=posted))
    return out


# Sources read in this order; a role two sources list is kept from the first. LinkedIn is last, so a role another
# source also lists is kept from that source, whose link does not go through LinkedIn.
ORDER = ('simplify', 'simplify-issue', 'jobright-ca', 'jobright-us', 'discord', 'linkedin')


def keep(rows):
    """(listings to add, {reason: count} of the rows dropped)."""
    stats = {}
    count = lambda k: stats.__setitem__(k, stats.get(k, 0) + 1)
    on = sources.enabled_map()
    by_url, _ = screen_queue.records()
    applied = screen_queue.applied_roles()
    handled_ct = handled_company_titles()
    seen_roles, seen_ct, seen_urls, kept = set(), set(), set(), []
    for x in sorted(rows, key=lambda r: ORDER.index(r['source']) if r['source'] in ORDER else len(ORDER)):
        company, title, loc, url = x['company'], x['title'], x['location'], x['url']
        if not on.get(x['source'], True):
            count('source-off:' + x['source'])
            continue
        if not url.startswith('http') or not company.strip():
            count('no-link-or-company')
            continue
        if not SWE_RE.search(title) or BAD_TITLE_RE.search(title):
            count('not-swe-or-grad-title')
            continue
        uk, rk, ct = url_key(url), role_key(company, title, loc), company_title(company, title)
        if rk in applied or rk in seen_roles or uk in seen_urls:
            count('dup-role')
            continue
        if x['source'] == 'linkedin' and (ct in handled_ct or ct in seen_ct):
            count('dup-company-title')
            continue
        if uk in by_url:
            count('has-record:' + by_url[uk][3])
            continue
        seen_roles.add(rk)
        seen_ct.add(ct)
        seen_urls.add(uk)
        country = 'CANADA' if (CA_LOC_RE.search(loc) or x['source'] == 'jobright-ca') else 'US'
        kept.append(dict(x, country=country, uk=uk, rk=rk))
    return kept, stats
