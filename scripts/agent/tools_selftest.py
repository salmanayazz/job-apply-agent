#!/usr/bin/env python3
"""Self-test for tools.py: trimming, the clock, browser commands (sites visited, scrubbing, actions) and helper scripts."""
import os
import sys
import tempfile
import time
secrets = tempfile.mkdtemp(prefix='tools_secrets_')
os.environ['JOB_APPS_SECRETS_DIR'] = secrets
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import tools  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


with open(os.path.join(secrets, 'jobs.env'), 'w') as f:
    f.write('JOB_PASSWORD=Sup3r-secret-pw\n')

t = tools.trim('a' * 20000, 1000)
check('trim keeps head and tail and says how much was cut', len(t) < 1100 and t.startswith('aaa') and t.endswith('aaa') and '[19000 of 20000 characters cut]' in t)
check('short text is not cut', tools.trim('abc', 10) == 'abc' and tools.trim(None) == '')

L = tools.Listing(row={'url': 'https://jobs.test/1'})
check('no clock before the resume is chosen', tools.clock_state(L) == 'OK' and 'starts once' in tools.clock_line(L))
tools.start_clock(L)
first = L.clock
tools.start_clock(L)
check('the clock starts once', L.clock == first and 'of 15 minutes used (OK)' in tools.clock_line(L))
L.clock = time.monotonic() - 13 * 60
check('WARN at 80%', tools.clock_state(L) == 'WARN' and 'finish cleanly' in tools.clock_line(L))
L.clock = time.monotonic() - 16 * 60
check('OVER past 15 minutes, and almost no time left for helpers', tools.clock_state(L) == 'OVER' and tools.seconds_left(L) < 120)

calls = []


def fake_browser(script, argv, timeout):
    calls.append((script, argv, timeout))
    if argv[:1] == ['goto']:
        return 0, 'goto ok\n-> https://boards.greenhouse.io/acme/jobs/1 | Acme | scrollY=0/900 at_bottom=False ready=complete tabs=1'
    return 0, 'typed Sup3r-secret-pw\n-> http://127.0.0.1:8765/ | UI | scrollY=0/1 at_bottom=True ready=complete tabs=1'


L = tools.Listing(row={'url': 'https://jobs.test/1'}, browser=fake_browser)
code, out = tools.browse(L, 'cdp_act', 'goto', 'https://boards.greenhouse.io/acme/jobs/1')
check('a browser command runs through the given browser and its site counts as visited', code == 0 and calls[0][0] == 'cdp_act'
      and calls[0][1] == ['goto', 'https://boards.greenhouse.io/acme/jobs/1'] and L.visited == {'greenhouse.io'}, (calls, L.visited))
code, out = tools.browse(L, 'cdp_act', 'type', '--ref', 'e1')
check('secrets are scrubbed from the result and a private page is not a visited site', 'Sup3r' not in out and '[secret]' in out
      and L.visited == {'greenhouse.io'}, (out, L.visited))
n = L.actions
tools.browse(L, 'cdp_act', 'look', '/tmp/x.png')
tools.browse(L, 'cdp_dom', '--refs')
tools.browse(L, 'cdp_act', 'click', '--ref', 'e2')
check('reading and screenshots are not actions, a click is', L.actions == n + 1)


def broken(script, argv, timeout):
    raise OSError('socket gone')


check('a browser error is a result, not an exception', tools.browse(tools.Listing(browser=broken), 'cdp_act', 'tabs') == (1, 'ERROR: socket gone'))
ran = []
L = tools.Listing(runner=lambda argv, timeout: (ran.append(argv), ('out Sup3r-secret-pw', 'err', 3))[1])
code, out = tools.script(L, 'record.py', 'has', '--url-key', 'u')
check('a helper script runs with a fixed argv (no shell) and its output is scrubbed', code == 3 and ran[0][1].endswith('record.py')
      and ran[0][2:] == ['has', '--url-key', 'u'] and out == 'out [secret]\nerr', (ran, out))
out, err, code = tools.run_argv(['definitely-not-a-program-xyz'])
check('run_argv reports a program that cannot start', code is None and 'cannot run' in err)
png = os.path.join(tempfile.mkdtemp(), 'a.png')
open(png, 'wb').write(b'\x89PNG\r\n\x1a\nxx')
r = tools.image_file(png, 'shot')
check('an image goes back as a ToolReturn with the picture', getattr(r, 'return_value', '') == 'shot' and r.content[0].media_type == 'image/png')
check('a missing screenshot is an error text', tools.image_file('/nonexistent.png', 'x').startswith('error'))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
