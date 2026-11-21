#!/usr/bin/env python3
"""Self test for simplify_autofill.py and page_capture.py on throwaway pages (own headless Firefox; see
selftest_lib.py). The fake Simplify panel sits in a CLOSED shadow root, as the real add-on's does: page scripts
cannot see into it, the browser's locators can."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from selftest_lib import Harness, HERE  # noqa: E402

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


def simplify(T, tab, *argv):
    p = subprocess.run([sys.executable, os.path.join(HERE, 'simplify_autofill.py'), '--tab', tab.id] + list(argv),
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

    dest = os.path.join(T.tmp, 'capture.html')
    tab.js("(document.body.insertAdjacentHTML('beforeend', '<style>p.cap{color:rgb(1,2,3)}</style><p class=cap onclick=\"x()\">CAPTURED TEXT</p>'), 1)")
    p = subprocess.run([sys.executable, os.path.join(HERE, 'page_capture.py'), '--tab', tab.id, '--out', dest],
                       capture_output=True, text=True, env=T.env, timeout=120)
    html = open(dest, encoding='utf-8').read() if os.path.exists(dest) else ''
    T.check('page_capture saves the page with its CSS inlined, without scripts or handlers',
            p.returncode == 0 and 'CAPTURED TEXT' in html and 'rgb(1, 2, 3)' in html and '<script' not in html
            and 'onclick' not in html and '<base href=' in html, p.stdout + p.stderr + html[:300])
finally:
    T.finish()
