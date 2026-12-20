#!/usr/bin/env python3
"""Self test for simplify_autofill.py and page_capture.py on throwaway pages (own headless Firefox; see
selftest_lib.py). The fake Simplify panel sits in a CLOSED shadow root, as the real add-on's does: page scripts
cannot see into it, the browser's locators can."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from selftest_lib import Harness  # noqa: E402

PANEL = """<!doctype html><title>FORM</title><label for=fn>First name</label><input id=fn>
<div id=host></div>
<script>
const root = document.getElementById('host').attachShadow({mode: 'closed'});
root.innerHTML = '<div><span>Autofill</span><button id=go>Autofill this page</button><p id=st></p></div>';
root.getElementById('go').onclick = () => setTimeout(() => {
  document.getElementById('fn').value = 'Jane';
  root.getElementById('go').remove();
  root.getElementById('st').innerHTML = '<b>Autofill complete</b> <i>Required (3 of 4 filled)</i> <i>Optional (1 of 2 filled)</i>';
}, 800);
</script>"""

# Simplify that never finishes: the button turns into "Autofilling..." and stays (the Paylocity / UKG hang).
HUNG = """<!doctype html><title>HUNG</title><label for=fn>First name</label><input id=fn>
<div id=host></div>
<script>
const root = document.getElementById('host').attachShadow({mode: 'closed'});
root.innerHTML = '<div><button id=go>Autofill this page</button></div>';
root.getElementById('go').onclick = () => { root.getElementById('go').textContent = 'Autofilling...'; root.getElementById('go').disabled = true; };
</script>"""


def simplify(T, tab, *argv):
    p = subprocess.run([sys.executable, config.script('simplify_autofill.py'), '--tab', tab.id] + list(argv),
                       capture_output=True, text=True, env=T.env, timeout=180)
    return p.returncode, p.stdout + p.stderr


T = Harness()
try:
    tab = T.open(PANEL)
    T.check('the page itself cannot see into the closed shadow root', tab.js("document.getElementById('host').shadowRoot") is None)
    rc, out = simplify(T, tab, '--dry-run', '--wait', '5')
    T.check('dry run finds the button inside the closed shadow root', rc == 0 and 'Autofill this page' in out, out)
    rc, out = simplify(T, tab, '--wait', '5', '--done-timeout', '15')
    T.check('click, wait for "Autofill complete" and report the counts',
            rc == 0 and 'Required 3/4' in out and 'Optional 1/2' in out and tab.js("document.getElementById('fn').value") == 'Jane', out)
    rc, out = simplify(T, tab, '--wait', '2')
    T.check('a second run sees the finished panel and does not click again', rc == 0 and 'already autofilled' in out, out)
    blank = T.open('<title>NOFORM</title><p>nothing</p>')
    rc, out = simplify(T, blank, '--wait', '2')
    T.check('no panel: exit 1 with NOT FOUND', rc == 1 and 'NOT FOUND' in out, out)
    simplify(T, blank, '--forget-hung')
    hung = T.open(HUNG)
    rc, out = simplify(T, hung, '--wait', '5', '--done-timeout', '4')
    T.check('a panel stuck on "Autofilling": exit 3 with STUCK and the reload advice', rc == 3 and 'STUCK' in out and 'reload' in out, out)
    rc, out = simplify(T, hung, '--wait', '2')
    T.check('after a hang, Simplify stays off on that site: exit 1 SKIPPED without clicking', rc == 1 and 'SKIPPED' in out, out)
    rc, out = simplify(T, hung, '--forget-hung')
    rc2, out2 = simplify(T, hung, '--wait', '2', '--dry-run')
    T.check('--forget-hung turns it back on', rc == 0 and 'SKIPPED' not in out2 and 'NOT FOUND' in out2, out + out2)

    dest = os.path.join(T.tmp, 'capture.html')
    tab.js("(document.body.insertAdjacentHTML('beforeend', '<style>p.cap{color:rgb(1,2,3)}</style><p class=cap onclick=\"x()\">CAPTURED TEXT</p>'), 1)")
    p = subprocess.run([sys.executable, config.script('page_capture.py'), '--tab', tab.id, '--out', dest],
                       capture_output=True, text=True, env=T.env, timeout=120)
    html = open(dest, encoding='utf-8').read() if os.path.exists(dest) else ''
    T.check('page_capture saves the page with its CSS inlined, without scripts or handlers',
            p.returncode == 0 and 'CAPTURED TEXT' in html and 'rgb(1, 2, 3)' in html and '<script' not in html
            and 'onclick' not in html and '<base href=' in html, p.stdout + p.stderr + html[:300])

    # attempt.py posting: the employer's posting page goes into the current attempt's folder
    from selftest_lib import Server
    srv = Server({'/jobs/42': '<title>SWE Intern</title><nav>Home Jobs</nav><h1>Software Engineering Intern</h1>'
                              '<p>About the role: build reliable services.</p><ul><li>Python</li><li>Go</li></ul>'
                              '<script>tracking()</script>'})
    post = T.open(url=srv.url('/jobs/42'), wait=1.5)
    subprocess.run([sys.executable, config.script('budget.py'), 'start', '--listing', 'https://jobright.ai/jobs/info/' + 'd' * 24,
                    '--name', 'Acme - SWE Intern', '--run-log', '2026-11-21T00-00-00Z.jsonl'], capture_output=True, text=True, env=T.env)
    p = subprocess.run([sys.executable, config.script('attempt.py'), 'posting', '--tab', post.id],
                       capture_output=True, text=True, env=T.env, timeout=120)
    m = json.loads(subprocess.run([sys.executable, config.script('attempt.py'), 'show'], capture_output=True, text=True, env=T.env).stdout or 'null') or {}
    d = os.path.join(T.env['JOB_APPS_RECORDS'], m.get('id', 'x'))
    txt = open(os.path.join(d, 'posting.txt'), encoding='utf-8').read() if os.path.exists(os.path.join(d, 'posting.txt')) else ''
    T.check('attempt.py posting saves the page and its description text into the attempt',
            p.returncode == 0 and 'build reliable services' in txt and '- Python' in txt and 'tracking()' not in txt
            and m.get('posting_url') == srv.url('/jobs/42') and m.get('run') == '2026-11-21T00-00-00Z', p.stdout + p.stderr + txt[:300])
    srv.stop()
finally:
    T.finish()
