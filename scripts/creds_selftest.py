#!/usr/bin/env python3
"""Self-test for creds.py and for per-site passwords in cdp_act.py. Uses FAKE passwords in a temp folder.
Never touches the real secrets folder. Opens and closes its own browser tabs."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

tmp = tempfile.mkdtemp(prefix='creds_test_', dir='/home/hermes/scratch')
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

empty = tempfile.mkdtemp(prefix='creds_empty_', dir='/home/hermes/scratch')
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

bad = tempfile.mkdtemp(prefix='creds_bad_', dir='/home/hermes/scratch')
with open(os.path.join(bad, 'jobs.env'), 'w') as f:
    f.write('JOB_EMAIL=a@b.co\nJOB_PASSWORD=x\n')
with open(os.path.join(bad, 'site_passwords.txt'), 'w') as f:
    f.write('this line has no equals sign\n')
env_bad = dict(os.environ, JOB_APPS_SECRETS_DIR=bad)
r = subprocess.run([sys.executable, os.path.join(HERE, 'creds.py'), 'check'], capture_output=True, text=True, env=env_bad)
check('creds.py check fails on a malformed file', r.returncode == 1 and 'ERROR' in r.stdout)
r = subprocess.run([sys.executable, os.path.join(HERE, 'creds.py'), 'check'], capture_output=True, text=True)
check('creds.py check passes on a good file', r.returncode == 0)
r = subprocess.run([sys.executable, os.path.join(HERE, 'creds.py'), 'which', 'a.b.localhost'], capture_output=True, text=True)
check('creds.py which names the entry and hides the password', "b.localhost" in r.stdout and 'PW_' not in r.stdout + r.stderr)
r = subprocess.run([sys.executable, os.path.join(HERE, 'creds.py'), 'list'], capture_output=True, text=True)
check('creds.py list hides passwords', 'PW_' not in r.stdout + r.stderr and 'abc=def' not in r.stdout)

# ---- browser tests: the password must be chosen from the host of the page the field is on ----
import cdp_act as A  # noqa: E402

FORM = (b"<!doctype html><title>CRED TEST</title><label for=p>Password</label><input id=p type=password>"
        b"<label for=c>Confirm password</label><input id=c type=password><label for=e>Email</label><input id=e>")


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.send_header('Content-Length', str(len(FORM)))
        self.end_headers()
        self.wfile.write(FORM)

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(('0.0.0.0', 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
opened = []


def open_tab(url):
    t = json.loads(A.http('/json/new?' + url, 'PUT'))
    opened.append(t['id'])
    time.sleep(2.0)
    idx = [i for i, x in enumerate(A.pages()) if x['id'] == t['id']][0]
    return idx, A.WS(t['webSocketDebuggerUrl'])


def act(*argv):
    p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_act.py')] + list(argv), capture_output=True, text=True)
    return p.stdout + p.stderr


leaks = []
try:
    for host, want, label in (('a.b.localhost', 'PW_B_LOCAL', 'most specific entry wins over a shorter one'),
                              ('x.localhost', 'PW_LOCAL', 'another subdomain uses the parent entry'),
                              ('127.0.0.1', 'PW_DEFAULT', 'no matching entry uses the default')):
        idx, ws = open_tab('http://%s:%d/' % (host, port))
        got_host = ws.eval('location.hostname')
        o1 = act('type', '--tab', str(idx), '--label', 'Password', '--secret', 'password')
        o2 = act('type', '--tab', str(idx), '--label', 'Confirm password', '--secret', 'password')
        o3 = act('type', '--tab', str(idx), '--label', 'Email', '--secret', 'email')
        v1 = ws.eval("document.getElementById('p').value")
        v2 = ws.eval("document.getElementById('c').value")
        v3 = ws.eval("document.getElementById('e').value")
        check('browser (%s): %s' % (host, label), got_host == host and v1 == want and v2 == want, 'host=%r' % got_host)
        check('browser (%s): email typed from jobs.env' % host, v3 == 'tester@example.com')
        leaks.append(o1 + o2 + o3)
        if host == '127.0.0.1':
            o4 = act('type', '--tab', str(idx), '--label', 'Password', '--secret', 'password', '--site', 'ciena.wd3.myworkdayjobs.com', '--clear')
            check('browser: --site overrides the page host', ws.eval("document.getElementById('p').value") == 'PW_WORKDAY')
            leaks.append(o4)
finally:
    for tid in opened:
        try:
            A.http('/json/close/' + tid)
        except Exception:
            pass
    srv.shutdown()
text = '\n'.join(leaks)
check('no password appears in the tool output', 'PW_' not in text and 'abc=def' not in text)
check('tool output names the entry used', "site entry 'b.localhost'" in text and 'default password' in text)
for d in (tmp, empty, bad):
    shutil.rmtree(d, ignore_errors=True)
print('\nSUMMARY: %d passed, %d failed' % (sum(results), len(results) - sum(results)))
sys.exit(0 if all(results) else 1)
