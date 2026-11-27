#!/usr/bin/env python3
"""Self-test for record.py in a temp folder with a temp lock. Never touches the real records."""
import os
import subprocess
import sys
import tempfile
import shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

os.makedirs(config.SCRATCH, exist_ok=True)
tmp = tempfile.mkdtemp(prefix='rec_test_', dir=config.SCRATCH)
env = dict(os.environ, JOB_APPS_DATA_DIR=tmp + '/data', JOB_APPS_LOCK=tmp + '/lock', JOB_APPS_EVENTS=tmp + '/events.jsonl',
           JOB_APPS_ANSWERS=tmp + '/answers', JOB_APPS_LISTING=tmp + '/current_listing.json',
           JOB_APPS_RECORDS=tmp + '/applications', JOB_APPS_RUN_LOGS=tmp + '/run_logs')  # never touch the real metrics log
res = []


def run(*a):
    p = subprocess.run([sys.executable, config.script('record.py')] + list(a), capture_output=True, text=True, env=env)
    return p.returncode, (p.stdout + p.stderr).strip()


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def lines(name):
    try:
        return open(tmp + '/data/' + name).read().splitlines()
    except FileNotFoundError:
        return []


U = 'https://JobRight.ai/jobs/info/6ADA8D64950EF68D51838B77?utm_source=1&x=2/'
rc, out = run('write', 'pending', '--url-key', U, '--role-key', 'Rivian & VW|Software Eng. Intern|Vancouver, BC', '--reason', 'submitting')
check('PENDING is written', rc == 0 and len(lines('attempted_jobs.txt')) == 1, out)
a = lines('attempted_jobs.txt')[0].split(' | ')
check('URL key is normalised (lowercase, no query, no trailing slash)', a[1] == 'https://jobright.ai/jobs/info/6ada8d64950ef68d51838b77', a)
check('role key has punctuation stripped and keeps the pipes', a[2] == 'rivian vw|software eng intern|vancouver bc', a)
check('line has six fields', len(a) == 6, a)
rc, out = run('write', 'PENDING', '--url-key', U, '--role-key', 'x|y|z')
check('same status within 15 minutes is not duplicated', 'already recorded' in out and len(lines('attempted_jobs.txt')) == 1, out)
rc, out = run('write', 'APPLIED', '--url-key', U, '--role-key', 'Rivian & VW|Software Eng. Intern|Vancouver, BC', '--company', 'Rivian', '--role', 'SWE Intern',
              '--listing-url', 'https://jobs.ashbyhq.com/x/abc', '--reason', 'confirmation page seen', '--run-log', tmp + '/run.jsonl', '--listing', 'Rivian - SWE Intern', '--fields-fixed', 'Location,Phone')
check('APPLIED is written to attempted_jobs.txt', rc == 0 and len(lines('attempted_jobs.txt')) == 2, out)
ap = lines('applied_jobs.txt')
check('APPLIED also writes one applied_jobs.txt line with the URL key', len(ap) == 1 and ap[0].split(' | ')[4] == 'https://jobright.ai/jobs/info/6ada8d64950ef68d51838b77', ap)
check('run log gets one JSON line', len(lines('../run.jsonl')) == 1 and '"status": "APPLIED"' in lines('../run.jsonl')[0], lines('../run.jsonl'))
rc, out = run('write', 'APPLIED', '--url-key', U, '--role-key', 'a|b|c')
check('a second APPLIED is not duplicated', len(lines('applied_jobs.txt')) == 1, out)
rc, out = run('write', 'BLOCKED', '--url-key', 'rivianvw-embedded-summer2027-ashby', '--role-key', 'a|b|c')
check('a made-up key is refused', rc != 0 and 'full http' in out and len(lines('attempted_jobs.txt')) == 2, out)
rc, out = run('write', 'DONE', '--url-key', U, '--role-key', 'a|b|c')
check('an unknown status is refused', rc != 0 and 'STATUS must be' in out, out)
rc, out = run('write', 'FAILED', '--url-key', 'https://example.com/jobs/1', '--role-key', 'a|b|c', '--reason', 'line one\nline | two')
last = lines('attempted_jobs.txt')[-1].split(' | ')
check('pipes and newlines in a reason cannot break the format', len(last) == 6 and last[5] == 'line one line two', last)
rc, out = run('write', 'FAILED', '--url-key', 'https://example.com/jobs/2', '--role-key', 'a|b|c', '--reason', 'short', '--run-log', tmp + '/run2.jsonl',
              '--step', 'workday step 3', '--detail', 'clicked Next\nsaw error banner', '--debug-dir', tmp)
import json as _j
j = _j.loads(lines('../run2.jsonl')[0]) if lines('../run2.jsonl') else {}
check('step, detail and debug_dir go to the run log only', j.get('step') == 'workday step 3' and 'error banner' in j.get('detail', '') and j.get('debug_dir') == tmp and 'banner' not in lines('attempted_jobs.txt')[-1], j)
n1 = len(lines('attempted_jobs.txt'))
rc, out = run('write', 'BLOCKED', '--url-key', 'https://example.com/jobs/3', '--role-key', 'a|b|c', '--reason', 'x', '--debug-dir', 'DEBUG_DIR')
check('a --debug-dir that is not a folder (a placeholder) is refused and nothing is written', rc != 0 and 'not a folder' in out and len(lines('attempted_jobs.txt')) == n1, out)
rc, out = run('has', '--url-key', U)
check('has returns the newest status', 'APPLIED' in out, out)
rc, out = run('has', '--url-key', 'https://example.com/never')
check('has returns none for an unknown key', out == 'none', out)
n0 = len(lines('attempted_jobs.txt'))
rc, out = run('write', 'BLOCKED', '--url-key', 'https://jobright.ai/jobs/info/6afa63e6a68705504bebbb5', '--role-key', 'a|b|c', '--reason', 'x')
check('a cut-short Jobright listing id is refused and nothing is written', rc != 0 and '24 hex' in out and len(lines('attempted_jobs.txt')) == n0, out)

# attempt folders: budget.py start creates one, record.py write finishes it and keeps the uploaded resume
def py(code):
    p = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import config\n' % config.SCRIPTS + code], capture_output=True, text=True, env=env)
    return (p.stdout + p.stderr).strip()


L = 'https://jobright.ai/jobs/info/6b00f683a512f514bbde1bb5'
p = subprocess.run([sys.executable, config.script('budget.py'), 'start', '--listing', L, '--name', 'Acme - SWE Intern',
                    '--run-log', '2026-11-21T05-35-41Z.jsonl', '--location', 'Toronto, ON'], capture_output=True, text=True, env=env)
check('budget.py start creates the attempt', 'attempt 2026' in p.stdout, p.stdout + p.stderr)
os.makedirs(tmp + '/variants/2028-04')
open(tmp + '/variants/2028-04/resume.pdf', 'wb').write(b'%PDF-1.4 variant')
py("import answers; answers.log('set', cmd='upload', label='Resume/CV', value='resume.pdf', path=%r, ok=True)" % (tmp + '/variants/2028-04/resume.pdf'))
rc, out = run('write', 'APPLIED', '--url-key', L, '--role-key', 'Acme|SWE Intern|Toronto, ON', '--company', 'Acme', '--role', 'SWE Intern',
              '--listing-url', 'https://boards.greenhouse.io/acme/jobs/1', '--reason', 'confirmation seen', '--run-log', tmp + '/run3.jsonl', '--listing', 'Acme - SWE Intern')
m = _j.loads(py("import attempt, json; print(json.dumps(attempt.load(attempt.current_id())))") or 'null') or {}
check('the attempt is finished with status, run and apply URL', m.get('status') == 'APPLIED' and m.get('run') == '2026-11-21T05-35-41Z'
      and m.get('apply_url') == 'https://boards.greenhouse.io/acme/jobs/1' and m.get('country') == 'CANADA' and m.get('minutes') is not None, m)
check('the uploaded resume file is copied into the attempt', os.path.exists(os.path.join(tmp, 'applications', m.get('id', 'x'), 'resume.pdf'))
      and open(os.path.join(tmp, 'applications', m.get('id', 'x'), 'resume.pdf'), 'rb').read() == b'%PDF-1.4 variant', m)
j = _j.loads(lines('../run3.jsonl')[0]) if lines('../run3.jsonl') else {}
check('the run log line names the attempt', j.get('attempt') == m.get('id'), j)
rc, out = run('write', 'BLOCKED', '--url-key', 'https://example.com/jobs/9', '--role-key', 'beta|dev intern|seattle wa', '--attempts', '2',
              '--reason', 'prescreen CITIZEN', '--run-log', tmp + '/run3.jsonl', '--listing', 'Beta - Dev Intern')
j = _j.loads(lines('../run3.jsonl')[-1])
m2 = _j.loads(py("import attempt, json; print(json.dumps(attempt.load(%r)))" % j.get('attempt', '')) or 'null') or {}
check('a listing never started (prescreen) still gets its own attempt', m2.get('status') == 'BLOCKED' and m2.get('company') == 'Beta'
      and m2.get('country') == 'US' and m2.get('id') != m.get('id'), m2)

shutil.rmtree(tmp, ignore_errors=True)
print('\nSUMMARY: %d passed, %d failed' % (sum(res), len(res) - sum(res)))
sys.exit(0 if all(res) else 1)
