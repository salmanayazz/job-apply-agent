#!/usr/bin/env python3
"""Parse the SimplifyJobs README (HTML tables) into TSV.
Usage: simplify_parse.py README_FILE [AGE]
Output columns (tab separated): company, role, location, apply_url, age, flags
If AGE is given (e.g. 0d, or several: 0d,1d,2d), only rows with one of those exact ages are printed.
Continuation rows (company cell is the arrow char) inherit the previous company.
"""
import html
import re
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

src = open(sys.argv[1], encoding='utf-8').read()
want_age = sys.argv[2].split(',') if len(sys.argv) > 2 else None

FLAGS = {'\U0001F512': 'closed', '\U0001F6C2': 'no-sponsorship', '\U0001F1FA\U0001F1F8': 'us-citizenship', '\U0001F393': 'advanced-degree'}
ARROW = '\u21b3'


def text(cell):
    cell = re.sub(r'<br\s*/?>', ', ', cell)
    cell = re.sub(r'<[^>]+>', '', cell)
    return re.sub(r'\s+', ' ', html.unescape(cell)).strip()


prev_company = ''
rows = 0
for tr in re.findall(r'<tr>(.*?)</tr>', src, flags=re.S):
    tds = re.findall(r'<td[^>]*>(.*?)</td>', tr, flags=re.S)
    if len(tds) < 5:
        continue
    company = text(tds[0])
    company = re.sub('[\U0001F525]', '', company).strip()
    if company.startswith(ARROW) or not company:
        company = prev_company
    else:
        prev_company = company
    role_raw = text(tds[1])
    flags = [name for ch, name in FLAGS.items() if ch in role_raw or ch in text(tds[0])]
    role = re.sub('[\U0001F512\U0001F6C2\U0001F393\U0001F525]|\U0001F1FA\U0001F1F8', '', role_raw).strip()
    loc = text(tds[2])
    m = re.search(r'<a href="([^"]+)"[^>]*>\s*<img[^>]*alt="Apply"', tds[3])
    url = html.unescape(m.group(1)) if m else ''
    age = text(tds[4])
    if want_age and age not in want_age:
        continue
    rows += 1
    print('\t'.join([company, role, loc, url, age, ','.join(flags)]))
print('# rows=%d' % rows, file=sys.stderr)
