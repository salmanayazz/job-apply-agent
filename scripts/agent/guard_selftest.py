#!/usr/bin/env python3
"""Self-test for guard.py: secret scrubbing, the URL rule and the ID-number check. A throwaway secrets folder; no network."""
import os
import sys
import tempfile
secrets = tempfile.mkdtemp(prefix='guard_secrets_')
os.environ['JOB_APPS_SECRETS_DIR'] = secrets
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import guard  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


with open(os.path.join(secrets, 'jobs.env'), 'w') as f:
    f.write('# comment\nJOB_EMAIL=jane@example.com\nJOB_PASSWORD="Hunter2-default"\n')
with open(os.path.join(secrets, 'site_passwords.txt'), 'w') as f:
    f.write('myworkdayjobs.com = W0rkday!pass\nshort = abc\n')
with open(os.path.join(secrets, 'jobs.env.example'), 'w') as f:
    f.write('JOB_PASSWORD=example-not-secret\n')
os.environ['SOME_API_KEY'] = 'sk-test-1234567890'

t = guard.scrub('typed Hunter2-default and W0rkday!pass with key sk-test-1234567890 for jane@example.com')
check('secret values from the secrets files and key variables are scrubbed',
      'Hunter2' not in t and 'W0rkday' not in t and 'sk-test' not in t and t.count('[secret]') == 3, t)
check('an email address is not a secret, short values and .example files are ignored',
      'jane@example.com' in t and guard.scrub('abc example-not-secret') == 'abc example-not-secret')
with open(os.path.join(secrets, 'site_passwords.txt'), 'a') as f:
    f.write('greenhouse.io = Gr33nhouse#pw\n')
os.utime(os.path.join(secrets, 'site_passwords.txt'), (1, 2e9))
check('a changed secrets file is read again', guard.scrub('Gr33nhouse#pw') == '[secret]')
check('scrub keeps empty text as it is', guard.scrub('') == '' and guard.scrub(None) is None)

visited = {'greenhouse.io'}
check('the listing URL is always allowed', guard.url_problem('https://jobright.ai/jobs/info/1', listing='https://jobright.ai/jobs/info/1') == '')
check('a page of a visited site is allowed', guard.url_problem('https://boards.greenhouse.io/acme/jobs/2', visited) == '')
check('an unvisited site the page does not link to is refused', 'not a site' in guard.url_problem('https://evil.test/x', visited, lambda u: False))
check('an unvisited site the page links to is allowed', guard.url_problem('https://acme.wd3.myworkdayjobs.com/x', visited, lambda u: True) == '')
for u in ('http://127.0.0.1:8765/api/rounds', 'http://localhost/x', 'http://192.168.1.1/', 'http://10.0.0.5/', 'http://[::1]/',
          'http://172.20.1.1/', 'http://169.254.169.254/latest/meta-data', 'http://printer.local/'):
    check('private address refused: %s' % u, 'private' in guard.url_problem(u, visited, lambda x: True), guard.url_problem(u, visited, lambda x: True))
for u in ('file:///etc/passwd', 'about:config', 'javascript:alert(1)', 'moz-extension://x/y'):
    check('scheme refused: %s' % u, 'http' in guard.url_problem(u, visited, lambda x: True))

for v in ('123-456-789', '123 456 789', '123456789', '123-45-6789', '4111 1111 1111 1111'):
    check('refused value %s' % v, guard.value_problem(v).startswith('refused'), guard.value_problem(v))
for v in ('604-555-0100', '+1 604 555 0100', 'V5A 1S6', '2028-05-01', 'May 2028', '50000', '3.7', '1234 5678 9012 3456'):
    check('allowed value %s' % v, guard.value_problem(v) == '', guard.value_problem(v))
check('a 9-digit number the profile holds is allowed (the owner put it there)', guard.value_problem('301234567', 'Student number: 301234567') == '')
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
