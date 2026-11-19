#!/usr/bin/env python3
"""Self test for cdp_act.py on a throwaway page in a NEW tab. Does not touch other tabs."""
import json
import os
import subprocess
import sys
import time
import urllib.parse

sys.path.insert(0, '/home/hermes/job-apps/scripts')
import cdp_act as A

HTML = """<!doctype html><html><head><title>CDP SELFTEST</title></head><body>
<h1>Selftest form</h1>
<label for=em>Email address</label><input id=em type=email>
<label for=fn>First name</label><input id=fn type=text>
<label for=pw>Password</label><input id=pw type=password>
<label for=co>Country</label><select id=co><option>United States</option><option>Canada</option></select>
<label><input id=ag type=checkbox> I agree to terms</label>
<input id=up type=file>
<button id=b1 onclick="document.getElementById('out').innerText='CLICKED-1'">Save draft</button>
<div id=out>nothing</div>
<div style="height:2500px">spacer</div>
<button id=far onclick="document.getElementById('out').innerText='CLICKED-FAR'">Apply now far below</button>
<div style="height:600px">end</div>
</body></html>"""

results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + (' :: ' + str(detail) if detail else ''))


def run(*argv):
    p = subprocess.run([sys.executable, '/home/hermes/job-apps/scripts/cdp_act.py'] + list(argv), capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr)


url = 'data:text/html;charset=utf-8,' + urllib.parse.quote(HTML)
t = json.loads(A.http('/json/new?' + url, 'PUT'))
tid = t['id']
time.sleep(1.5)
idx = [i for i, x in enumerate(A.pages()) if x['id'] == tid][0]
tab = ['--tab', str(idx)]
ws = A.WS(t['webSocketDebuggerUrl'])


def val(js):
    return ws.eval(js)


try:
    rc, out = run('type', *tab, '--label', 'Email address', '--value', 'jane.doe@example.com')
    check('type email with @', val("document.getElementById('em').value") == 'jane.doe@example.com', out.strip().splitlines()[-2] if out else '')
    rc, out = run('type', *tab, '--label', 'First name', '--value', 'Jane')
    rc, out = run('type', *tab, '--label', 'First name', '--value', 'Janet', '--clear')
    check('clear and retype', val("document.getElementById('fn').value") == 'Janet')
    open('/home/hermes/scratch/selftest.env', 'w').write('JOB_EMAIL=a@b.co\nJOB_PASSWORD="s3cret!#pw"\n')
    rc, out = run('type', *tab, '--label', 'Password', '--env-file', '/home/hermes/scratch/selftest.env', '--env-key', 'JOB_PASSWORD')
    check('type secret from env file', val("document.getElementById('pw').value") == 's3cret!#pw')
    check('secret not echoed', 's3cret' not in out, out.strip().splitlines()[-2] if out else '')
    os.remove('/home/hermes/scratch/selftest.env')
    rc, out = run('select', *tab, '--label', 'Country', '--value', 'Canada')
    check('select option', val("document.getElementById('co').value") == 'Canada', out.strip().splitlines()[0] if out else '')
    rc, out = run('check', *tab, '--label', 'I agree to terms')
    check('check box', val("document.getElementById('ag').checked") is True, out.strip().splitlines()[0] if out else '')
    rc, out = run('click', *tab, '--text', 'Save draft')
    check('click button by text', val("document.getElementById('out').innerText") == 'CLICKED-1', out.strip().splitlines()[0] if out else '')
    rc, out = run('click', *tab, '--text', 'Apply now far below')
    check('click button far below (auto scroll)', val("document.getElementById('out').innerText") == 'CLICKED-FAR', out.strip().splitlines()[0] if out else '')
    rc, out = run('scroll', *tab, 'top')
    check('scroll top', val('Math.round(scrollY)') == 0)
    rc, out = run('scroll', *tab, '400')
    check('scroll wheel 400', 300 <= val('Math.round(scrollY)') <= 500, 'scrollY=%s' % val('Math.round(scrollY)'))
    rc, out = run('scroll', *tab, 'bottom')
    check('scroll bottom', val('scrollY + innerHeight >= document.documentElement.scrollHeight - 2') is True)
    open('/home/hermes/scratch/upload_test.txt', 'w').write('hello')
    rc, out = run('upload', *tab, '--sel', '#up', '--file', '/home/hermes/scratch/upload_test.txt')
    check('upload file', val("document.getElementById('up').files.length") == 1, out.strip().splitlines()[0] if out else '')
    rc, out = run('key', *tab, 'Tab')
    check('key press runs', rc == 0, out.strip().splitlines()[0] if out else '')
    rc, out = run('shot', *tab, '/home/hermes/scratch/selftest.png')
    check('screenshot saved', os.path.exists('/home/hermes/scratch/selftest.png') and os.path.getsize('/home/hermes/scratch/selftest.png') > 2000, out.strip())
    rc, out = run('wait', *tab, '--text', 'CLICKED-FAR', '--timeout', '3')
    check('wait for text', rc == 0)
    rc, out = run('click', *tab, '--text', 'No such button')
    check('missing element gives clear error', rc == 1 and 'no visible element' in out, out.strip())
    rc, out = run('tabs')
    check('tabs lists test tab', 'CDP SELFTEST' in out)
finally:
    try:
        A.http('/json/close/' + tid)
    except Exception as e:
        print('could not close test tab:', e)
    for f in ('/home/hermes/scratch/upload_test.txt',):
        if os.path.exists(f):
            os.remove(f)

bad = [r for r in results if not r[1]]
print('\nSUMMARY: %d passed, %d failed' % (len(results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
