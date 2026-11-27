#!/usr/bin/env python3
"""Make listings whose last attempt failed for a fixable reason eligible again, by removing their lines from attempted_jobs.txt.

  clear_preventable.py            list what would be cleared (nothing changes)
  clear_preventable.py --apply    back up attempted_jobs.txt next to itself, then remove those listings' lines (under the records lock)

A listing is cleared only when its NEWEST status is FAILED or BLOCKED, it was never APPLIED, and the reason matches a fixable
cause (tool or dropdown trouble, time limit, sign-in/account, email code, or a profile fact that now exists) and does NOT match
a real eligibility reason (citizenship, clearance, sponsorship, Master's/PhD, closed, deadline, CAPTCHA, LinkedIn, SSN).
"""
import fcntl
import os
import re
import shutil
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

F = os.path.join(os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR, 'attempted_jobs.txt')
LOCK = os.environ.get('JOB_APPS_LOCK') or config.LOCK

REAL = re.compile(r'citizen|clearance|sponsor|work authori[sz]|authori[sz]ed to work|u\.?s\.? person|master|phd|ms summer|graduate student|closed|no longer|deadline|expired|'
                  r'captcha|linkedin|social security|degree in|engineering degree|us-based school|located in the united states|'
                  r'french|bilingual|account exists|professional reference|supervisor|graduation date|too (early|late)|company mismatch|us school|already applied|duplicate', re.I)
FIXABLE = re.compile(r'sign-?in|password|account|create|verification|verify|one-time|otp|code could not|email code|'
                     r'10 minute|time limit|budget|dropdown|iframe|did not render|no (form )?fields|not reachable|not navigate|does not navigate|blank|stalled|unclear|covered|overlay|popup|'
                     r'not in resume|not answerable|not answered|resume does not|cannot be answered|not in (the )?profile|missing|not given|'
                     r'province|address|postal|housing|swift|ever worked|worked for|amazon|twitch|co-?op|thesis|gpa|high school|language|proficien|conflict|background|non-?compete|tutor|start year|start date|location \(city\)|country|home city|rating|'
                     r'signature|legal name|attest|export|age over|18\+|essential functions|overtime|attendance|debar|fda|dod|u\.?s\.? person radio|'
                     r'upload|resume source|select|oracle|smartrecruiters|greenhouse|workday|icims|apply menu|no application form', re.I)


def parse():
    last, order = {}, []
    for line in open(F, encoding='utf-8', errors='ignore').read().splitlines():
        p = [x.strip() for x in line.split(' | ')]
        if len(p) < 6:
            continue
        k = p[1].lower().split('?')[0].rstrip('/')
        if k not in last:
            order.append(k)
        last.setdefault('_all', {}).setdefault(k, []).append(p)
        last[k] = p
    return last, order


def main():
    apply = '--apply' in sys.argv
    last, order = parse()
    allp = last.pop('_all')
    clear = []
    for k in order:
        p = last[k]
        if any(x[3] == 'APPLIED' for x in allp[k]) or p[3] not in ('FAILED', 'BLOCKED'):
            continue
        reason = p[5]
        if REAL.search(reason) or not FIXABLE.search(reason) or re.match(r'(amazon|kinaxis|ibm|bytedance)\|', p[2]):  # amazon: needs an amazon.jobs password entry; kinaxis: CAPTCHA
            continue
        clear.append((k, p))
    for k, p in clear:
        print('%s | %s | %s | %s' % (p[3], p[2].split('|')[0][:28], p[2].split('|')[1][:34] if '|' in p[2] else '', p[5][:90]))
    print('\n%d of %d listings would be cleared' % (len(clear), len(order)))
    if not apply:
        return
    keys = {k for k, _ in clear}
    with open(LOCK, 'a') as lk:
        end = time.time() + 30
        while True:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    sys.exit('ERROR: records lock busy for 30s; a run is writing. Try again.')
                time.sleep(0.5)
        bak = F + '.bak-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        shutil.copy2(F, bak)
        kept, removed = [], 0
        for line in open(F, encoding='utf-8', errors='ignore').read().splitlines():
            p = [x.strip() for x in line.split(' | ')]
            if len(p) >= 6 and p[1].lower().split('?')[0].rstrip('/') in keys:
                removed += 1
                continue
            kept.append(line)
        open(F, 'w', encoding='utf-8').write('\n'.join(kept) + '\n')
        fcntl.flock(lk, fcntl.LOCK_UN)
    print('backup: %s\nremoved %d lines for %d listings' % (bak, removed, len(keys)))


if __name__ == '__main__':
    main()
