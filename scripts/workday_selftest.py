#!/usr/bin/env python3
"""Workday-style form test on a throwaway page: no labels (data-automation-id only), a honeypot field,
a hidden copy of the form behind a popup dialog. Uses a temp secrets folder with FAKE values."""
import json, os, subprocess, sys, tempfile, time, shutil, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
tmp = tempfile.mkdtemp(prefix='wd_test_', dir='/home/hermes/scratch')
open(tmp + '/jobs.env', 'w').write('JOB_EMAIL=wd@example.com\nJOB_PASSWORD=PW_DEFAULT\n')
open(tmp + '/site_passwords.txt', 'w').write('localhost = PW_WD\n')
os.environ['JOB_APPS_SECRETS_DIR'] = tmp
import cdp_act as A

HTML = """<!doctype html><title>WD TEST</title>
<div id=page><h2>Create Account</h2>
<div><input id=input-4 data-automation-id=email type=text style="display:block"></div>
<div><input id=input-5 data-automation-id=password type=password style="display:block"></div>
<div><input id=input-6 data-automation-id=verifyPassword type=password style="display:block"></div>
<div><input id=input-9 data-automation-id=createAccountCheckbox type=checkbox></div>
<input name=website data-automation-id=beecatcher type=text style="display:block">
<div style="height:600px"></div></div>
<div role=dialog data-automation-id=popUpDialog style="position:fixed;top:20px;left:20px;width:600px;height:400px;background:white;border:2px solid black">
<h2>Sign In</h2>
<div><input id=input-4 data-automation-id=email type=text style="display:block"></div>
<div><input id=input-5 data-automation-id=password type=password style="display:block"></div>
<input name=website data-automation-id=beecatcher type=text style="display:block">
<div style="position:relative;width:120px;height:36px"><button id=sib data-automation-id=signInSubmitButton style="width:120px;height:36px" onclick="this.dataset.hit=1">Sign In</button>
<div data-automation-id=click_filter role=button aria-label="Sign In" tabindex=0 style="position:absolute;inset:0" onclick="document.getElementById('sib').dataset.hit='overlay'"></div></div></div>"""
t = json.loads(A.http('/json/new?data:text/html;charset=utf-8,' + urllib.parse.quote(HTML), 'PUT'))
time.sleep(1.5)
idx = [i for i, x in enumerate(A.pages()) if x['id'] == t['id']][0]
ws = A.WS(t['webSocketDebuggerUrl'])
res = []
def run(*a):
    p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_act.py')] + list(a), capture_output=True, text=True)
    return p.stdout + p.stderr
def js(x): return ws.eval(x)
def check(n, ok, d=''):
    res.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + n + ('' if ok else ' :: ' + str(d)))
try:
    o1 = run('type', '--tab', str(idx), '--label', 'email', '--secret', 'email')
    o2 = run('type', '--tab', str(idx), '--label', 'password', '--secret', 'password', '--site', 'localhost')
    inner_email = js("document.querySelector('[role=dialog] [data-automation-id=email]').value")
    inner_pw = js("document.querySelector('[role=dialog] [data-automation-id=password]').value")
    outer_email = js("document.querySelector('#page [data-automation-id=email]').value")
    outer_pw = js("document.querySelector('#page [data-automation-id=password]').value")
    trap_a = js("[...document.querySelectorAll('[data-automation-id=beecatcher]')].map(e => e.value).join('')")
    check('unlabeled field found by data-automation-id (email) and filled in the popup', inner_email == 'wd@example.com', o1[-160:])
    check('unlabeled password field found and filled in the popup', inner_pw == 'PW_WD', o2[-160:])
    check('the form behind the popup was left alone', outer_email == '' and outer_pw == '')
    check('the honeypot field was never filled', trap_a == '')
    o3 = run('type', '--tab', str(idx), '--label', 'robots only', '--value', 'x')
    check('asking for the trap field by name is refused', 'no visible element' in o3 and js("[...document.querySelectorAll('[data-automation-id=beecatcher]')].map(e => e.value).join('')") == '', o3[-120:])
    dom = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_dom.py')], capture_output=True, text=True).stdout
    check('inspector labels unlabeled fields and flags the trap', 'TRAP FIELD' in dom and 'email' in dom and '[in popup]' in dom, dom[-300:])
    o4 = run('click', '--tab', str(idx), '--label', 'password')
    o5 = run('click', '--tab', str(idx), '--sel', '[role=dialog] input[type=password]')
    check('clicking a filled password field does not echo its value', 'PW_' not in o4 + o5, (o4 + o5)[-200:])
    o6 = run('click', '--tab', str(idx), '--text', 'Sign In', '--nth', '0')
    check('Workday click_filter overlay is not reported as covering the Sign In button', 'WARNING: another element covers' not in o6, o6[-200:])
    check('the click reached the Workday overlay', js("document.getElementById('sib').dataset.hit") in ('overlay', '1'), o6[-200:])
    check('no password in tool output', 'PW_' not in o1 + o2 + o3 + o4 + o5 + o6)
finally:
    try: A.http('/json/close/' + t['id'])
    except Exception: pass
    shutil.rmtree(tmp, ignore_errors=True)
print('\nSUMMARY: %d passed, %d failed' % (sum(res), len(res) - sum(res)))
sys.exit(0 if all(res) else 1)
