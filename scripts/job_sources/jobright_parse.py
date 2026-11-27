#!/usr/bin/env python3
"""List recent Jobright intern jobs from the server-rendered minisite page (no browser needed).
Usage: jobright_parse.py COUNTRY [MAX_HOURS]   COUNTRY = ca or us; MAX_HOURS default 24
Output (tab separated): company, title, location, work_model, posted_utc, age_hours, apply_url, qualifications_snippet
The server-rendered page holds only the 50 newest jobs; the page loads more as you scroll by POSTing to
/swan/mini-sites/list?position=N&count=50. This script does the same, paging until it passes MAX_HOURS
(or MAX_PAGES pages), so the 50-item cap no longer applies. Newest first, exact timestamps.
"""
import datetime
import json
import re
import subprocess
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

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

def age_h(ms):
    return (now - datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)).total_seconds() / 3600.0

# Scroll-equivalent: fetch further pages while the oldest job so far is still inside the window.
MAX_PAGES = 40
suffix = ''
if jobs and '?' in (jobs[0].get('applyUrl') or ''):
    suffix = '?' + jobs[0]['applyUrl'].split('?', 1)[1]
category = (pageprops_tab if (pageprops_tab := json.loads(m.group(1))['props']['pageProps'].get('initialActiveTab')) else 'intern:%s:swe' % country)
pos = len(jobs)
for _ in range(MAX_PAGES):
    if not jobs or age_h(jobs[-1]['postedDate']) > max_h:
        break
    r = subprocess.run(['curl', '-s', '-m', '60', '-A', 'Mozilla/5.0', '-H', 'Content-Type: application/json', '-X', 'POST',
                        'https://jobright.ai/swan/mini-sites/list?position=%d&count=50' % pos,
                        '-d', json.dumps({'category': category})], capture_output=True, text=True).stdout
    try:
        lst = json.loads(r)['result']['jobList']
    except Exception as e:
        print('WARN: pagination failed at position %d (%s); results may be capped' % (pos, e), file=sys.stderr)
        break
    if not lst:
        break
    for e in lst:
        pr = e.get('properties') or {}
        jobs.append({'postedDate': e['postedAt'], 'company': pr.get('company'), 'title': pr.get('title'),
                     'location': pr.get('location'), 'workModel': pr.get('workModel'),
                     'applyUrl': 'https://jobright.ai/jobs/info/%s%s' % (str(e.get('jobId')).replace('"', ''), suffix),
                     'qualifications': pr.get('qualifications')})
    pos += len(lst)
else:
    print('WARN: hit MAX_PAGES=%d; older jobs may be missed' % MAX_PAGES, file=sys.stderr)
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
