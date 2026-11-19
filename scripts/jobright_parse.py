#!/usr/bin/env python3
"""List recent Jobright intern jobs from the server-rendered minisite page (no browser needed).
Usage: jobright_parse.py COUNTRY [MAX_HOURS]   COUNTRY = ca or us; MAX_HOURS default 24
Output (tab separated): company, title, location, work_model, posted_utc, age_hours, apply_url, qualifications_snippet
The page holds the 50 newest jobs, sorted newest first, with exact timestamps.
"""
import datetime
import json
import re
import subprocess
import sys

country = sys.argv[1]
max_h = float(sys.argv[2]) if len(sys.argv) > 2 else 24.0
url = 'https://jobright.ai/minisites-jobs/intern/%s/swe?embed=true' % country
html = subprocess.run(['curl', '-sL', '-A', 'Mozilla/5.0', '-m', '60', url], capture_output=True, text=True).stdout
m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
if not m:
    print('ERROR: no __NEXT_DATA__ found', file=sys.stderr)
    sys.exit(2)
jobs = json.loads(m.group(1))['props']['pageProps'].get('initialJobs') or []
now = datetime.datetime.now(datetime.timezone.utc)
n = 0
for j in jobs:
    ts = datetime.datetime.fromtimestamp(j['postedDate'] / 1000, datetime.timezone.utc)
    age = (now - ts).total_seconds() / 3600.0
    if age > max_h:
        continue
    n += 1
    q = re.sub(r'\s+', ' ', str(j.get('qualifications') or ''))[:200]
    row = [j.get('company') or '', j.get('title') or '', j.get('location') or '', j.get('workModel') or '',
           ts.strftime('%Y-%m-%dT%H:%MZ'), '%.1f' % age, j.get('applyUrl') or '', q]
    print('\t'.join(x.replace('\t', ' ').replace('\n', ' ') for x in row))
print('# country=%s listed=%d within_%gh=%d' % (country, len(jobs), max_h, n), file=sys.stderr)
