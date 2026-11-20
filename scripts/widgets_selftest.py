#!/usr/bin/env python3
"""Self test for custom dropdowns (Workday/Oracle style), open shadow roots and file inputs inside iframes.
Uses a throwaway page in a NEW tab; touches nothing else."""
import json, os, subprocess, sys, tempfile, time, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cdp_act as A

HTML = """<!doctype html><title>WIDGETS</title><body>
<div id=host></div>
<button id=dd aria-haspopup=listbox aria-label="Phone Device Type Select One Required" onclick="setTimeout(()=>{
  const u=document.createElement('ul'); u.setAttribute('role','listbox'); u.id='lb1';
  for (const t of ['Home','Mobile','Work']) { const li=document.createElement('li'); li.setAttribute('role','option'); li.setAttribute('data-automation-id','promptOption'); li.textContent=t;
    li.onclick=()=>{ document.getElementById('dd').innerText=t; u.remove(); }; u.appendChild(li); }
  document.body.appendChild(u); }, 600)">Select One</button>
<br><input id=pv role=combobox aria-label="Province" onclick="if(!document.getElementById('lb2')){const u=document.createElement('ul'); u.id='lb2'; u.setAttribute('role','listbox');
  for (const t of ['AB','BC','ON']) { const li=document.createElement('li'); li.setAttribute('role','option'); li.textContent=t; li.onclick=()=>{document.getElementById('pv').value=t; u.remove();}; u.appendChild(li);} document.body.appendChild(u);}">
<br><button id=dd2 aria-haspopup=listbox aria-label="Never Opens Select One">Select One</button>
<div class="select__control"><div class="select__single-value">Bachelor's Degree</div><input id=dg role=combobox aria-label="Degree" value=""></div>
<fieldset><legend>Worked at Fortive?</legend><label><input type=radio name=q1 id=a1 style="position:absolute;opacity:0;width:0;height:0">Yes</label><label><input type=radio name=q1 id=a2 style="position:absolute;opacity:0;width:0;height:0">No</label></fieldset>
<fieldset><legend>Need visa?</legend><label><input type=radio name=q2 id=b1 style="position:absolute;opacity:0;width:0;height:0">Yes</label><label><input type=radio name=q2 id=b2 style="position:absolute;opacity:0;width:0;height:0">No</label></fieldset>
<div role=radio aria-checked=false id=cr onclick="this.setAttribute('aria-checked','true')" tabindex=0>Custom Yes</div>
<iframe id=fr srcdoc="<input type=file id=f>" style="width:300px;height:60px"></iframe>
<script>const r=document.getElementById('host').attachShadow({mode:'open'});
r.innerHTML='<label>Given name <input id=gn type=text></label> <button id=nx onclick="this.dataset.hit=1">Continue</button>';</script>
</body>"""
res = []
def check(n, ok, d=''):
    res.append(bool(ok)); print(('PASS ' if ok else 'FAIL ') + n + ('' if ok else ' :: ' + str(d)[:300]))
def tabidx():
    return str([i for i, x in enumerate(A.pages()) if x['id'] == t['id']][0])  # Chrome reorders its list as tabs are used
def run(*a):
    a = [tabidx() if x == '@TAB' else x for x in a]
    p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_act.py')] + list(a), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr

t = json.loads(A.http('/json/new?data:text/html;charset=utf-8,' + urllib.parse.quote(HTML), 'PUT'))
time.sleep(1.5)
idx = [i for i, x in enumerate(A.pages()) if x['id'] == t['id']][0]
tab = ['--tab', '@TAB']
ws = A.WS(t['webSocketDebuggerUrl'])
tmp = tempfile.NamedTemporaryFile(suffix='.pdf', delete=False); tmp.write(b'%PDF-1.4 test'); tmp.close()
try:
    rc, o = run('type', *tab, '--label', 'Given name', '--value', 'Ann')
    check('type finds a field inside an open shadow root', rc == 0 and ws.eval("document.getElementById('host').shadowRoot.getElementById('gn').value") == 'Ann', o)
    rc, o = run('click', *tab, '--text', 'Continue')
    check('click finds a button inside an open shadow root', rc == 0 and ws.eval("document.getElementById('host').shadowRoot.getElementById('nx').dataset.hit") == '1', o)
    rc, o = run('dropdown', *tab, '--label', 'Phone Device Type', '--value', 'Mobile')
    check('Workday-style dropdown: list renders late, option clicked', rc == 0 and ws.eval("document.getElementById('dd').innerText") == 'Mobile', o)
    rc, o = run('dropdown', *tab, '--label', 'Province', '--value', 'British Columbia|BC')
    check('Oracle-style combobox with codes only: alternative "BC" matched', rc == 0 and ws.eval("document.getElementById('pv').value") == 'BC', o)
    rc, o = run('dropdown', *tab, '--label', 'Never Opens', '--value', 'Anything')
    check('a dropdown that never opens fails loudly with a hint', rc == 1 and 'did not change' in o, o)
    rc, o = run('dropdown', *tab, '--label', 'Degree', '--value', "Bachelors|Bachelor's")
    check('react-select already holding the value is left alone (value lives outside the input)', rc == 0 and 'already set' in o, o)
    rc, o = run('check', *tab, '--label', 'No', '--near', 'Fortive')
    check('radio with hidden input: label clicked, right question chosen', rc == 0 and ws.eval("document.getElementById('a2').checked && !document.getElementById('b2').checked"), o)
    rc, o = run('check', *tab, '--label', 'No', '--near', 'visa')
    check('second Yes/No group picked by --near', rc == 0 and ws.eval("document.getElementById('b2').checked && document.getElementById('a2').checked"), o)
    run('activate', *tab); time.sleep(0.5)
    dom = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_dom.py')], capture_output=True, text=True).stdout
    check('inspector lists shadow-root fields and dropdown triggers', 'Given name' in dom and 'dropdown' in dom, dom[-400:])
    import re as _re
    m = _re.search(r'\n  Degree \|[^\n]*', dom)
    check('inspector reports the react-select Degree as filled', m and m.group(0).strip().endswith('True'), m.group(0) if m else dom[-300:])
    rc, o = run('upload', *tab, '--sel', 'input[type=file]', '--file', tmp.name)
    check('upload reaches a file input inside a same-origin iframe', rc == 0 and '1 file' in o, o)
finally:
    try: A.http('/json/close/' + t['id'])
    except Exception: pass
    os.unlink(tmp.name)
print('\nSUMMARY: %d passed, %d failed' % (sum(res), len(res) - sum(res)))
sys.exit(0 if all(res) else 1)
