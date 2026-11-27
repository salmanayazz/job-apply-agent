#!/usr/bin/env python3
"""Prescreen Jobright listings over the CLI (no browser).
Usage: prescreen.py JOB_ID_OR_URL [...]
For each Jobright detail page prints one line:
  id | company | title | published | FLAGS | snippets
FLAGS: TITLE_MASTERS, TITLE_PHD (title says Masters/PhD only), EDU_SNIPPET (qualification text mentions
graduation, enrolled, degree level, or class year), NO_DATA (page had no qualification text).
Snippets are the exact qualification sentences that mention graduation/enrollment/degree, so the agent can
compare them with the resume dates in ~/job-apps/professional-portfolio/resume.tex. This script never decides eligibility by itself.
"""
import json
import re
import subprocess
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

KEY = re.compile(r'graduat|enrolled|enrollment|currently pursuing|pursuing a|final.year|rising|class of|master|ph\.?d|doctor|bachelor|undergrad|returning to|expected', re.I)


def job_id(s):
    m = re.search(r'([0-9a-f]{24})', s)
    return m.group(1) if m else s


for arg in sys.argv[1:]:
    jid = job_id(arg)
    url = 'https://jobright.ai/jobs/info/' + jid
    html = subprocess.run(['curl', '-sL', '-A', 'Mozilla/5.0', '-m', '40', url], capture_output=True, text=True).stdout
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        print('%s | ? | ? | ? | NO_DATA | page had no __NEXT_DATA__' % jid)
        continue
    try:
        jr = json.loads(m.group(1))['props']['pageProps']['dataSource']['jobResult']
    except Exception:
        print('%s | ? | ? | ? | NO_DATA | unexpected page shape' % jid)
        continue
    title = jr.get('jobTitle') or ''
    company = (json.loads(m.group(1))['props']['pageProps']['dataSource'].get('companyResult') or {}).get('companyName') or ''
    quals = jr.get('qualifications') or {}
    texts = list(quals.get('mustHave') or []) + list(quals.get('preferredHave') or [])
    texts += list(jr.get('coreResponsibilities') or [])
    snippets = []
    for t in texts:
        t = re.sub(r'\s+', ' ', str(t)).strip()
        if KEY.search(t):
            snippets.append(t[:220])
    flags = []
    if re.search(r"master|m\.?s\.?\b|graduate student", title, re.I):
        flags.append('TITLE_MASTERS')
    if re.search(r'ph\.?d|doctoral', title, re.I):
        flags.append('TITLE_PHD')
    if snippets:
        flags.append('EDU_SNIPPET')
    if not texts:
        flags.append('NO_DATA')
    print(' | '.join([jid, company, title[:90], str(jr.get('publishTime') or ''), ','.join(flags) or 'NONE', ' // '.join(snippets[:4])]))
