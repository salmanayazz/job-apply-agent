#!/usr/bin/env python3
"""Workday-style form test on a throwaway page: no labels (data-automation-id only), a honeypot field,
a hidden copy of the form behind a popup dialog, and the click_filter overlay. Uses a temp secrets folder
with FAKE values and its own headless Firefox (see selftest_lib.py)."""
import os
import shutil
import sys
import tempfile

sec = tempfile.mkdtemp(prefix='wd_test_')
open(sec + '/jobs.env', 'w').write('JOB_EMAIL=wd@example.com\nJOB_PASSWORD=PW_DEFAULT\n')
open(sec + '/site_passwords.txt', 'w').write('localhost = PW_WD\n')
os.environ['JOB_APPS_SECRETS_DIR'] = sec
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from selftest_lib import Harness  # noqa: E402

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

T = Harness()
try:
    tab = T.open(HTML)
    js = tab.js
    _, o1 = tab.act('type', '--label', 'email', '--secret', 'email')
    _, o2 = tab.act('type', '--label', 'password', '--secret', 'password', '--site', 'localhost')
    T.check('unlabeled field found by data-automation-id (email) and filled in the popup', js("document.querySelector('[role=dialog] [data-automation-id=email]').value") == 'wd@example.com', o1)
    T.check('unlabeled password field found and filled in the popup', js("document.querySelector('[role=dialog] [data-automation-id=password]').value") == 'PW_WD', o2)
    T.check('the form behind the popup was left alone', js("document.querySelector('#page [data-automation-id=email]').value") == '' and js("document.querySelector('#page [data-automation-id=password]').value") == '')
    trap = "[...document.querySelectorAll('[data-automation-id=beecatcher]')].map(e => e.value).join('')"
    T.check('the honeypot field was never filled', js(trap) == '')
    _, o3 = tab.act('type', '--label', 'robots only', '--value', 'x')
    T.check('asking for the trap field by name is refused', 'no visible element' in o3 and js(trap) == '', o3)
    dom = tab.dom()
    T.check('inspector labels unlabeled fields and flags the trap', 'TRAP FIELD' in dom and 'email' in dom and '[in popup]' in dom, dom[-300:])
    _, o4 = tab.act('click', '--label', 'password')
    _, o5 = tab.act('click', '--sel', '[role=dialog] input[type=password]')
    T.check('clicking a filled password field does not echo its value', 'PW_' not in o4 + o5, o4 + o5)
    _, o6 = tab.act('click', '--text', 'Sign In', '--nth', '0')
    T.check('Workday click_filter overlay is not reported as covering the Sign In button', 'covers the target' not in o6, o6)
    T.check('the click reached the Workday overlay', js("document.getElementById('sib').dataset.hit") in ('overlay', '1'), o6)
    T.check('no password in tool output', 'PW_' not in o1 + o2 + o3 + o4 + o5 + o6)
finally:
    shutil.rmtree(sec, ignore_errors=True)
    T.finish()
