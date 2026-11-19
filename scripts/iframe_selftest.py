#!/usr/bin/env python3
"""Throwaway test: type/click/select inside a SAME-ORIGIN iframe using cdp_act.py. Opens and closes its own tab."""
import json, os, subprocess, sys, time, urllib.parse
sys.path.insert(0, '/home/hermes/job-apps/scripts')
import cdp_act as A

INNER = ("<label for=e>Email</label><input id=e type=email>"
         "<label for=c>I consent</label><input id=c type=checkbox>"
         "<button id=b onclick=\"document.getElementById('o').innerText='IFRAME-CLICKED'\">Continue</button><div id=o>none</div>")
OUTER = "<!doctype html><title>IFRAME TEST</title><h1>outer</h1><iframe id=f style='width:500px;height:300px' srcdoc=\"%s\"></iframe>" % INNER.replace('"', '&quot;')
url = 'data:text/html;charset=utf-8,' + urllib.parse.quote(OUTER)
t = json.loads(A.http('/json/new?' + url, 'PUT'))
time.sleep(1.5)
idx = [i for i, x in enumerate(A.pages()) if x['id'] == t['id']][0]
tab = ['--tab', str(idx)]
ws = A.WS(t['webSocketDebuggerUrl'])
res = []
def run(*a):
    p = subprocess.run([sys.executable, '/home/hermes/job-apps/scripts/cdp_act.py'] + list(a), capture_output=True, text=True)
    return p.stdout + p.stderr
def inner(js):
    return ws.eval("document.getElementById('f').contentDocument." + js)
try:
    run('type', *tab, '--label', 'Email', '--value', 'jane.doe@example.com')
    res.append(('type @ into iframe field', inner("getElementById('e').value") == 'jane.doe@example.com'))
    run('check', *tab, '--label', 'I consent')
    res.append(('check box in iframe', inner("getElementById('c').checked") is True))
    run('click', *tab, '--text', 'Continue')
    res.append(('click button in iframe', inner("getElementById('o').innerText") == 'IFRAME-CLICKED'))
    out = subprocess.run([sys.executable, '/home/hermes/job-apps/scripts/cdp_dom.py'], capture_output=True, text=True).stdout
finally:
    A.http('/json/close/' + t['id'])
for n, ok in res:
    print(('PASS ' if ok else 'FAIL ') + n)
sys.exit(0 if all(ok for _, ok in res) else 1)
