#!/usr/bin/env python3
"""Self-test for creds.py and for per-site passwords in cdp_act.py. Uses FAKE passwords in a temp folder.
Never touches the real secrets folder. Opens and closes its own browser tabs."""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

os.makedirs(config.SCRATCH, exist_ok=True)
tmp = tempfile.mkdtemp(prefix='creds_test_', dir=config.SCRATCH)
os.environ['JOB_APPS_SECRETS_DIR'] = tmp
with open(os.path.join(tmp, 'jobs.env'), 'w') as f:
    f.write('JOB_EMAIL=tester@example.com\nJOB_PASSWORD="PW_DEFAULT"\n')
with open(os.path.join(tmp, 'site_passwords.txt'), 'w') as f:
    f.write("""# comment line
myworkdayjobs.com = PW_WORKDAY
icims.com=PW_ICIMS
careers-kinaxis.icims.com = PW_KINAXIS
*.amazon.jobs = PW_AMAZON
https://Greenhouse.io/some/path = PW_GREEN
eq.example = abc=def==
b.localhost = PW_B_LOCAL
localhost = PW_LOCAL
""")
os.chmod(os.path.join(tmp, 'jobs.env'), 0o600)
os.chmod(os.path.join(tmp, 'site_passwords.txt'), 0o600)

import creds  # noqa: E402

results = []


def check(name, ok, detail=''):
    results.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ((' :: ' + str(detail)) if (detail and not ok) else ''))


cases = [
    ('ciena.wd3.myworkdayjobs.com', 'PW_WORKDAY', 'myworkdayjobs.com'),
    ('myworkdayjobs.com', 'PW_WORKDAY', 'myworkdayjobs.com'),
    ('CIENA.WD3.MyWorkdayJobs.com:443', 'PW_WORKDAY', 'myworkdayjobs.com'),
    ('https://aptiv.wd3.myworkdayjobs.com/en-US/job/x', 'PW_WORKDAY', 'myworkdayjobs.com'),
    ('evilmyworkdayjobs.com', 'PW_DEFAULT', 'default'),
    ('myworkdayjobs.com.evil.org', 'PW_DEFAULT', 'default'),
    ('careers-kinaxis.icims.com', 'PW_KINAXIS', 'careers-kinaxis.icims.com'),
    ('other-co.icims.com', 'PW_ICIMS', 'icims.com'),
    ('passport.amazon.jobs', 'PW_AMAZON', 'amazon.jobs'),
    ('amazon.jobs', 'PW_AMAZON', 'amazon.jobs'),
    ('boards.greenhouse.io', 'PW_GREEN', 'greenhouse.io'),
    ('foo.eq.example', 'abc=def==', 'eq.example'),
    ('example.org', 'PW_DEFAULT', 'default'),
    ('', 'PW_DEFAULT', 'default'),
]
for host, want_pw, want_entry in cases:
    pw, entry = creds.lookup(host)
    check('lookup %-50s -> %s' % (host or '(empty)', want_entry), pw == want_pw and entry == want_entry, entry)
check('email comes from jobs.env', creds.email() == 'tester@example.com')
check('resolve password label for an entry', creds.resolve('password', 'x.myworkdayjobs.com')[1] == "the site entry 'myworkdayjobs.com'")
check('resolve password label for the default', creds.resolve('password', 'example.org')[1] == 'the default password')

empty = tempfile.mkdtemp(prefix='creds_empty_', dir=config.SCRATCH)
with open(os.path.join(empty, 'jobs.env'), 'w') as f:
    f.write('JOB_EMAIL=a@b.co\n')
with open(os.path.join(empty, 'site_passwords.txt'), 'w') as f:
    f.write('myworkdayjobs.com = PW_WORKDAY\n')
os.environ['JOB_APPS_SECRETS_DIR'] = empty
check('matching entry works with no default set', creds.lookup('a.myworkdayjobs.com')[0] == 'PW_WORKDAY')
try:
    creds.lookup('example.org')
    check('no entry and no default raises a clear error', False)
except RuntimeError as e:
    check('no entry and no default raises a clear error', 'JOB_PASSWORD' in str(e))
os.environ['JOB_APPS_SECRETS_DIR'] = tmp

bad = tempfile.mkdtemp(prefix='creds_bad_', dir=config.SCRATCH)
with open(os.path.join(bad, 'jobs.env'), 'w') as f:
    f.write('JOB_EMAIL=a@b.co\nJOB_PASSWORD=x\n')
with open(os.path.join(bad, 'site_passwords.txt'), 'w') as f:
    f.write('this line has no equals sign\n')
env_bad = dict(os.environ, JOB_APPS_SECRETS_DIR=bad)
r = subprocess.run([sys.executable, config.script('creds.py'), 'check'], capture_output=True, text=True, env=env_bad)
check('creds.py check fails on a malformed file', r.returncode == 1 and 'ERROR' in r.stdout)
r = subprocess.run([sys.executable, config.script('creds.py'), 'check'], capture_output=True, text=True)
check('creds.py check passes on a good file', r.returncode == 0)
r = subprocess.run([sys.executable, config.script('creds.py'), 'which', 'a.b.localhost'], capture_output=True, text=True)
check('creds.py which names the entry and hides the password', "b.localhost" in r.stdout and 'PW_' not in r.stdout + r.stderr)
r = subprocess.run([sys.executable, config.script('creds.py'), 'list'], capture_output=True, text=True)
check('creds.py list hides passwords', 'PW_' not in r.stdout + r.stderr and 'abc=def' not in r.stdout)

# ---- browser tests: the password must be chosen from the host of the frame the field is in ----
from selftest_lib import Harness, Server  # noqa: E402

FORM = ("<!doctype html><title>CRED TEST</title><label for=p>Password</label><input id=p type=password>"
        "<label for=c>Confirm password</label><input id=c type=password><label for=e>Email</label><input id=e>")
T = Harness()
T.results = results
srv = Server({'/': FORM})
leaks = []
try:
    for host, want, label in (('a.b.localhost', 'PW_B_LOCAL', 'most specific entry wins over a shorter one'),
                              ('x.localhost', 'PW_LOCAL', 'another subdomain uses the parent entry'),
                              ('127.0.0.1', 'PW_DEFAULT', 'no matching entry uses the default')):
        tab = T.open(url=srv.url('/', host=host), wait=2.0)
        got_host = tab.js('location.hostname')
        o1 = tab.act('type', '--label', 'Password', '--secret', 'password')[1]
        o2 = tab.act('type', '--label', 'Confirm password', '--secret', 'password')[1]
        o3 = tab.act('type', '--label', 'Email', '--secret', 'email')[1]
        v1, v2, v3 = (tab.js("document.getElementById('%s').value" % i) for i in 'pce')
        check('browser (%s): %s' % (host, label), got_host == host and v1 == want and v2 == want, 'host=%r' % got_host)
        check('browser (%s): email typed from jobs.env' % host, v3 == 'tester@example.com')
        leaks.append(o1 + o2 + o3)
        if host == '127.0.0.1':
            o4 = tab.act('type', '--label', 'Password', '--secret', 'password', '--site', 'ciena.wd3.myworkdayjobs.com', '--clear')[1]
            check('browser: --site overrides the page host', tab.js("document.getElementById('p').value") == 'PW_WORKDAY')
            leaks.append(o4)
    # a login form embedded from another site: the password follows the iframe's host, not the outer page's
    srv.add('/outer', '<title>OUTER</title><iframe src="%s" style="width:600px;height:300px"></iframe>' % srv.url('/', host='a.b.localhost'))
    tab = T.open(url=srv.url('/outer'), wait=2.5)
    o5 = tab.act('type', '--label', 'Password', '--secret', 'password')[1]
    check('browser: a field in a cross-origin iframe uses the iframe host entry', tab.js("document.getElementById('p').value", 'a.b.localhost') == 'PW_B_LOCAL', o5)
    leaks.append(o5)
finally:
    srv.stop()
    text = '\n'.join(leaks)
    check('no password appears in the tool output', 'PW_' not in text and 'abc=def' not in text)
    check('tool output names the entry used', "site entry 'b.localhost'" in text and 'default password' in text)
    for d in (tmp, empty, bad):
        shutil.rmtree(d, ignore_errors=True)
    T.finish()
