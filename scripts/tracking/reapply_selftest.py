#!/usr/bin/env python3
"""Self-test for reapply.py and its effect on screen_queue.py and record.py. Temp folders only; never the real records."""
import os
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

tmp = tempfile.mkdtemp(prefix='reapply_test_')
env = dict(os.environ, JOB_APPS_DATA_DIR=tmp + '/data', JOB_APPS_LOCK=tmp + '/lock', JOB_APPS_EVENTS=tmp + '/events.jsonl',
           JOB_APPS_ANSWERS=tmp + '/answers', JOB_APPS_LISTING=tmp + '/current_listing.json',
           JOB_APPS_RECORDS=tmp + '/applications', JOB_APPS_RUN_LOGS=tmp + '/run_logs')
res = []


LEFT = """import json, os, sys
sys.path.insert(0, %r)
import config, reapply, screen_queue as sq
by_url, _ = sq.records()
done = sq.applied_roles()
rows = reapply.queue_rows() + json.loads(sys.argv[1])
print(' '.join('%%s:%%s' %% (x['company'], sq.screen_row(x)[1] if x['source'] == 'reapply' else 'left') for x in rows if not sq.done_already(x, by_url, done)))
""" % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def left(*rows):
    """The listings not handled yet (pending reapply requests first), each as company:screening reason."""
    import json
    p = subprocess.run([sys.executable, '-c', LEFT, json.dumps(list(rows))], capture_output=True, text=True, env=env)
    return (p.stdout + p.stderr).strip()


def run(script, *a):
    p = subprocess.run([sys.executable, config.script(script)] + list(a), capture_output=True, text=True, env=env)
    return p.returncode, (p.stdout + p.stderr).strip()


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


U = 'https://jobright.ai/jobs/info/6ac74bb1744463a18c9315ab'
RK = 'tenstorrent|ai software intern canada|toronto on'
os.makedirs(tmp + '/data')
OTHER = dict(country='CANADA', company='Other Co', title='SWE Intern', location='Vancouver, BC', url='https://other.example/1',
             source='simplify', uk='https://other.example/1', rk='other co|swe intern|vancouver bc')
T = dict(OTHER, company='Tenstorrent', url=U, uk=U, rk=RK)
run('record.py', 'write', 'FAILED', '--url-key', U, '--role-key', RK, '--reason', 'dropdown would not open')
out = left(T, OTHER)
check('a recorded listing is not in the queue', 'Tenstorrent' not in out and 'Other Co' in out, out)
rc, out = run('reapply.py', 'add', '--url-key', U + '?utm=x', '--role-key', RK, '--company', 'Tenstorrent', '--title', 'AI Software Intern',
              '--location', 'Toronto, ON')
check('add makes a pending request', rc == 0 and 'pending since' in out, out)
rc, out = run('reapply.py', 'add', '--url-key', U, '--role-key', RK, '--company', 'Tenstorrent', '--title', 'AI Software Intern')
check('a second add for a pending key changes nothing', len(open(tmp + '/data/reapply.jsonl').read().splitlines()) == 1, out)
rc, out = run('reapply.py', 'pending')
check('pending prints a listing with source reapply and country from the location', out.startswith('CANADA\tTenstorrent\t') and '\treapply\t' in out
      and 'pending=1' in out, out)
out = left(OTHER)
check('the reapply listing comes first despite its older record', out.startswith('Tenstorrent:'), out)
check('a reapply listing is never screened', 'Tenstorrent:reapply requested by the owner' in out, out)
rc, out = run('reapply.py', 'cancel', '--url-key', U)
out2 = left(T)
check('cancel drops it from the queue again', out == 'cancelled' and 'Tenstorrent' not in out2, out + out2)
run('reapply.py', 'add', '--url-key', U, '--role-key', RK, '--company', 'Tenstorrent', '--title', 'AI Software Intern')
run('record.py', 'write', 'PENDING', '--url-key', U, '--role-key', RK, '--reason', 'submitting')
rc, out = run('reapply.py', 'pending')
check('a PENDING record does not use the request up', 'pending=1' in out, out)
run('record.py', 'write', 'APPLIED', '--url-key', U, '--role-key', RK, '--reason', 'confirmation seen', '--company', 'Tenstorrent',
    '--role', 'AI Software Intern')
rc, out = run('reapply.py', 'pending')
out2 = left(T)
check('the final record marks the request done and the listing leaves the queue', 'pending=0' in out and 'Tenstorrent' not in out2, out + out2)
rc, out = run('reapply.py', 'list')
check('list shows the done request with its attempt', '"state": "done"' in out and '"attempt": "2026' in out, out)
rc, out = run('reapply.py', 'add', '--url-key', 'not-a-url', '--role-key', RK, '--company', 'x', '--title', 'y')
check('a key that is not a URL is refused', rc != 0, out)

shutil.rmtree(tmp, ignore_errors=True)
print('\nSUMMARY: %d passed, %d failed' % (sum(res), len(res) - sum(res)))
sys.exit(0 if all(res) else 1)
