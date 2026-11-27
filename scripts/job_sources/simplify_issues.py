#!/usr/bin/env python3
"""Read new-listing issues of the SimplifyJobs internship repo as TSV, in the same columns as simplify_parse.py.
Usage: simplify_issues.py [MAX_AGE_HOURS=24] [--file ISSUES_JSON]
Positions are posted as issues (label new_internship, a form with Link / Company / Title / Location ...) before
the maintainers merge them into the README, so they show up here first. Output columns (tab separated): company,
role, location, apply_url, age (e.g. 5h), flags (closed, no-sponsorship, us-citizenship, advanced-degree), issue_url.
Only open issues created within MAX_AGE_HOURS are printed. Edit issues (edit_internship) are skipped.
--file reads a saved API response instead of calling GitHub (self test).
"""
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

REPO = 'SimplifyJobs/Summer2027-Internships'
API = 'https://api.github.com/repos/%s/issues?state=open&labels=new_internship&per_page=100' % REPO


def fields(body):
    """The form's '### Heading' sections as {heading: text}; '_No response_' becomes ''."""
    out = {}
    for m in re.finditer(r'^### (.+?)\n(.*?)(?=^### |\Z)', body or '', flags=re.S | re.M):
        v = m.group(2).strip()
        out[m.group(1).strip().lower()] = '' if v == '_No response_' else v
    return out


def get(f, *starts):
    for k, v in f.items():
        if any(k.startswith(s) for s in starts):
            return v
    return ''


def rows(issues, max_hours, now=None):
    now = now or datetime.now(timezone.utc)
    for i in issues:
        if 'pull_request' in i or 'new_internship' not in [l['name'] for l in i.get('labels', [])]:
            continue
        hours = (now - datetime.fromisoformat(i['created_at'].replace('Z', '+00:00'))).total_seconds() / 3600
        if hours > max_hours:
            continue
        f = fields(i.get('body'))
        url = get(f, 'link to internship')
        url = url.split()[0] if url else ''
        if not url.startswith('http'):
            continue
        spons = get(f, 'does this internship offer sponsorship').lower()
        flags = []
        if get(f, 'is this internship currently accepting').lower().startswith('no'):
            flags.append('closed')
        if 'not offer' in spons:
            flags.append('no-sponsorship')
        if 'citizenship' in spons:
            flags.append('us-citizenship')
        if '[x]' in get(f, 'advanced degree').lower():
            flags.append('advanced-degree')
        company = get(f, 'company name') or i['title']
        yield [company, get(f, 'internship title') or i['title'], get(f, 'location'), url,
               '%dh' % hours, ','.join(flags), i['html_url']]


def main():
    args = sys.argv[1:]
    path = None
    if '--file' in args:
        k = args.index('--file')
        path = args[k + 1]
        del args[k:k + 2]
    max_hours = float(args[0]) if args else 24
    if path:
        issues = json.load(open(path, encoding='utf-8'))
    else:
        req = urllib.request.Request(API, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/vnd.github+json'})
        issues = json.load(urllib.request.urlopen(req, timeout=60))
    n = 0
    for r in rows(issues, max_hours):
        n += 1
        print('\t'.join(c.replace('\t', ' ').replace('\n', ' ') for c in r))
    print('# issue rows=%d' % n, file=sys.stderr)


if __name__ == '__main__':
    main()
