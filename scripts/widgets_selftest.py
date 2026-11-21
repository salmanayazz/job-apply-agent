#!/usr/bin/env python3
"""Self test for custom dropdowns (Workday/Oracle/react-select style), hidden radios, ARIA checkboxes, open shadow
roots, and same-origin and CROSS-ORIGIN iframes. Own headless Chrome by default (see selftest_lib.py)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from selftest_lib import Harness, Server  # noqa: E402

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
<div role=checkbox aria-checked=false id=cr onclick="this.setAttribute('aria-checked', this.getAttribute('aria-checked') === 'true' ? 'false' : 'true')" tabindex=0>Custom consent</div>
<iframe id=fr srcdoc="<label for=e>Frame email</label><input id=e type=email><label for=c>I consent</label><input id=c type=checkbox><button id=b onclick=&quot;document.getElementById('o').innerText='IFRAME-CLICKED'&quot;>Frame continue</button><div id=o>none</div><input type=file id=f>" style="width:400px;height:120px"></iframe>
<script>const r=document.getElementById('host').attachShadow({mode:'open'});
r.innerHTML='<label>Given name <input id=gn type=text></label> <button id=nx onclick="this.dataset.hit=1">Continue</button>';</script>
</body>"""

# Cross-origin: the outer page is served from 127.0.0.1, the form iframe from localhost (a different site).
XFORM = """<!doctype html><title>EMBED</title><body>
<label for=xn>Legal first name</label><input id=xn>
<label><input type=checkbox id=xc> I accept the privacy notice</label>
<button id=xdd aria-haspopup=listbox aria-label="Pronouns" onclick="if(!document.getElementById('xl')){const u=document.createElement('ul');u.id='xl';u.setAttribute('role','listbox');
 for(const t of ['He/him','She/her','Decline']){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=t;li.onclick=()=>{document.getElementById('xdd').innerText=t;u.remove();};u.appendChild(li);} document.body.appendChild(u);}">Select One</button>
<input type=file id=xf>
<button id=xs onclick="document.getElementById('xo').innerText='EMBED-SUBMITTED'">Submit application</button><div id=xo>-</div>
</body>"""

T = Harness()
srv = Server({'/form': XFORM})
srv.add('/outer', '<!doctype html><title>CAREERS</title><h1>Careers page</h1>'
                  '<iframe id=gh src="%s" style="width:700px;height:400px"></iframe>' % srv.url('/form', host='localhost'))
up = os.path.join(T.tmp, 'resume_test.pdf')
open(up, 'wb').write(b'%PDF-1.4 test')
try:
    tab = T.open(HTML)
    rc, o = tab.act('type', '--label', 'Given name', '--value', 'Ann')
    T.check('type finds a field inside an open shadow root', rc == 0 and tab.js("document.getElementById('host').shadowRoot.getElementById('gn').value") == 'Ann', o)
    rc, o = tab.act('click', '--text', 'Continue')
    T.check('click finds a button inside an open shadow root', rc == 0 and tab.js("document.getElementById('host').shadowRoot.getElementById('nx').dataset.hit") == '1', o)
    rc, o = tab.act('dropdown', '--label', 'Phone Device Type', '--list')
    T.check('dropdown --list prints the real options without choosing', rc == 0 and 'options (' in o and 'mobile' in o.lower(), o)
    rc, o = tab.act('dropdown', '--label', 'Phone Device Type', '--value', 'Mobile')
    T.check('Workday-style dropdown: list renders late, option clicked', rc == 0 and tab.js("document.getElementById('dd').innerText") == 'Mobile', o)
    rc, o = tab.act('dropdown', '--label', 'Province', '--value', 'British Columbia|BC')
    T.check('Oracle-style combobox with codes only: alternative "BC" matched', rc == 0 and tab.js("document.getElementById('pv').value") == 'BC', o)
    rc, o = tab.act('dropdown', '--label', 'Never Opens', '--value', 'Anything')
    T.check('a dropdown that never opens fails loudly with a hint', rc == 1 and 'did not change' in o, o)
    rc, o = tab.act('dropdown', '--label', 'Degree', '--value', "Bachelors|Bachelor's")
    T.check('react-select already holding the value is left alone (value lives outside the input)', rc == 0 and 'already set' in o, o)
    rc, o = tab.act('check', '--label', 'No', '--near', 'Fortive')
    T.check('radio with hidden input: label clicked, right question chosen', rc == 0 and tab.js("document.getElementById('a2').checked && !document.getElementById('b2').checked"), o)
    rc, o = tab.act('check', '--label', 'No', '--near', 'visa')
    T.check('second Yes/No group picked by --near', rc == 0 and tab.js("document.getElementById('b2').checked && document.getElementById('a2').checked"), o)
    rc, o = tab.act('check', '--label', 'Custom consent')
    T.check('ARIA checkbox (div role=checkbox) ticked and verified', rc == 0 and tab.js("document.getElementById('cr').getAttribute('aria-checked')") == 'true', o)
    rc, o = tab.act('type', '--label', 'Frame email', '--value', 'jane.doe@example.com')
    T.check('type into a same-origin iframe field', rc == 0 and tab.js("document.getElementById('fr').contentDocument.getElementById('e').value") == 'jane.doe@example.com', o)
    rc, o = tab.act('check', '--label', 'I consent')
    T.check('check a box in a same-origin iframe', rc == 0 and tab.js("document.getElementById('fr').contentDocument.getElementById('c').checked") is True, o)
    rc, o = tab.act('click', '--text', 'Frame continue')
    T.check('click a button in a same-origin iframe', rc == 0 and tab.js("document.getElementById('fr').contentDocument.getElementById('o').innerText") == 'IFRAME-CLICKED', o)
    rc, o = tab.act('upload', '--sel', 'input[type=file]', '--file', up)
    T.check('upload reaches a file input inside a same-origin iframe', rc == 0 and '1 file' in o, o)
    dom = tab.dom()
    T.check('inspector lists shadow-root fields, dropdown triggers and iframe fields', 'Given name' in dom and 'dropdown' in dom and 'Frame email [in iframe' in dom, dom[-600:])
    m = re.search(r'\n  Degree \|[^\n]*', dom)
    T.check('inspector reports the react-select Degree as filled', m and m.group(0).strip().endswith('True'), m.group(0) if m else dom[-300:])

    x = T.open(url=srv.url('/outer'), wait=2.5)
    T.check('test setup: the embed iframe really is cross-origin', x.js("document.getElementById('gh').contentDocument === null") is True)
    dom = x.dom()
    T.check('inspector reads fields inside a cross-origin iframe', 'Legal first name [in iframe localhost]' in dom and 'Submit application [in iframe localhost]' in dom, dom[-600:])
    rc, o = x.act('type', '--label', 'Legal first name', '--value', 'Ann')
    T.check('type into a cross-origin iframe field', rc == 0 and x.js("document.getElementById('xn').value", 'localhost') == 'Ann', o)
    rc, o = x.act('check', '--label', 'I accept the privacy notice')
    T.check('check a box in a cross-origin iframe', rc == 0 and x.js("document.getElementById('xc').checked", 'localhost') is True, o)
    rc, o = x.act('dropdown', '--label', 'Pronouns', '--value', 'Decline')
    T.check('custom dropdown in a cross-origin iframe', rc == 0 and x.js("document.getElementById('xdd').innerText", 'localhost') == 'Decline', o)
    rc, o = x.act('upload', '--sel', '#xf', '--file', up)
    T.check('upload into a cross-origin iframe', rc == 0 and x.js("document.getElementById('xf').files.length", 'localhost') == 1, o)
    rc, o = x.act('click', '--text', 'Submit application')
    T.check('click a button in a cross-origin iframe', rc == 0 and x.js("document.getElementById('xo').innerText", 'localhost') == 'EMBED-SUBMITTED', o)
    rc, o = x.act('wait', '--text', 'EMBED-SUBMITTED', '--timeout', '3')
    T.check('wait sees text inside a cross-origin iframe', rc == 0, o)
    T.check('Chrome still up and no tab closed by the tools', T.page_count() == T.before + 2)
finally:
    srv.stop()
    T.finish()
