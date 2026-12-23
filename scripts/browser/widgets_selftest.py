#!/usr/bin/env python3
"""Self test for custom dropdowns (Workday/Oracle/react-select style), hidden radios, ARIA checkboxes, open shadow
roots, and same-origin and CROSS-ORIGIN iframes. Own headless Firefox by default (see selftest_lib.py)."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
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

# A custom dropdown whose list renders as elements (for dropdown --ref --list, then click --ref on an option).
DDREF = """<!doctype html><title>DDREF</title><form><label>Phone type</label>
<button id=dd type=button aria-haspopup=listbox onclick="if(!document.getElementById('lb')){const u=document.createElement('ul');u.id='lb';u.setAttribute('role','listbox');
 for(const t of ['Home','Mobile','Work']){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=t;li.onclick=()=>{document.getElementById('dd').innerText=t;u.remove();};u.appendChild(li);} document.body.appendChild(u);}">Select One</button></form>"""

# Cross-origin: the outer page is served from 127.0.0.1, the form iframe from localhost (a different site).
XFORM = """<!doctype html><title>EMBED</title><body>
<label for=xn>Legal first name</label><input id=xn>
<label><input type=checkbox id=xc> I accept the privacy notice</label>
<button id=xdd aria-haspopup=listbox aria-label="Pronouns" onclick="if(!document.getElementById('xl')){const u=document.createElement('ul');u.id='xl';u.setAttribute('role','listbox');
 for(const t of ['He/him','She/her','Decline']){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=t;li.onclick=()=>{document.getElementById('xdd').innerText=t;u.remove();};u.appendChild(li);} document.body.appendChild(u);}">Select One</button>
<input type=file id=xf>
<div class="field-error" role=alert>Resume is required</div>
<button id=xs onclick="document.getElementById('xo').innerText='EMBED-SUBMITTED'">Submit application</button><div id=xo>-</div>
</body>"""

# Cases from the 2026-11-20 run: a dropzone that clears its input, a dropdown that ignores the click,
# Workday-style Month/Year boxes, a covered duplicate Email field, and Yes/No answered by plain buttons.
RUN2 = """<!doctype html><title>RUN2</title><body>
<div class=slot><div>Resume/CV</div><input type=file id=dz onchange="const n=this.files[0].name; setTimeout(()=>{this.value=''; document.getElementById('dzs').innerHTML=n+' <button type=button>Remove file</button>';},300)"><div id=dzs></div></div>
<div class=slot><div>Cover letter</div><input type=file id=dead onchange="this.value=''"></div>
<button id=stuck aria-haspopup=listbox aria-label="Legally entitled to work" onclick="if(!document.getElementById('sl')){const u=document.createElement('ul');u.id='sl';u.setAttribute('role','listbox');
 for(const t of ['Yes','No']){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=t;li.onclick=()=>u.remove();u.appendChild(li);} document.body.appendChild(u);}">No</button>
<div data-automation-id=dateInputWrapper><input id=mm aria-label=Month size=2><input id=yy aria-label=Year size=4></div>
<div style="position:relative;height:34px"><input id=em1 aria-label=Email style="position:absolute;top:0;left:0"><input id=code aria-label="Verification code" style="position:absolute;top:0;left:0;width:300px;height:30px;z-index:2"></div>
<input id=em2 aria-label=Email>
<input type=date id=nd aria-label="Available start date">
<input id=prev aria-label="Previous email" value="Jane Doe">
<div><p>Do you require visa sponsorship now or in the future?</p><div><button class="_option_q _x" onclick="pick(this)">Yes</button><button class="_option_q" onclick="pick(this)">No</button></div></div>
<div><p>Are you legally authorized to work in Canada?</p><div><button class="_option_q" onclick="pick(this)">Yes</button><button class="_option_q" onclick="pick(this)">No</button></div></div>
<script>
function pick(b){ for (const x of b.parentElement.children) x.classList.remove('_active_q1'); b.classList.add('_active_q1'); }
const mm=document.getElementById('mm'), yy=document.getElementById('yy');
mm.addEventListener('input', ()=>{ if (mm.value.length >= 2) yy.focus(); });
yy.addEventListener('focus', ()=>{ if (!mm.value) mm.focus(); });
</script></body>"""

# Workday questionnaire dropdowns whose question is plain text (aria-label holds only the current answer), a native
# select sent to `dropdown`, and a "How did you hear" multiselect whose category opens a sub-list.
WDQ = """<!doctype html><title>WDQ</title><body>
<script>function lst(b, opts){ if (document.getElementById('L')) return; const u=document.createElement('ul'); u.id='L'; u.setAttribute('role','listbox');
  for (const t of opts){ const li=document.createElement('li'); li.setAttribute('role','option'); li.setAttribute('data-automation-id','promptOption'); li.textContent=t;
    li.onclick=()=>{ b.innerText=t; b.setAttribute('aria-label', t+' Required'); u.remove(); }; u.appendChild(li); } document.body.appendChild(u); }</script>
<div data-automation-id=formField-q1><div><div>Will you now or in the future require sponsorship for employment visa status?</div></div>
 <div><div><button id=q1 aria-haspopup=listbox aria-label="No Required" onclick="lst(this,['Yes','No'])">No</button>
 <input type=text style="position:absolute;width:1px;height:1px;opacity:0"></div></div></div>
<div data-automation-id=formField-q2><div><div>Are you willing to travel up to 25% of the time?</div></div>
 <div><div><button id=q2 aria-haspopup=listbox aria-label="Select One Required" onclick="lst(this,['Yes','No'])">Select One</button>
 <input type=text style="position:absolute;width:1px;height:1px;opacity:0"></div></div></div>
<label for=pw>Password</label><input type=password id=pw>
<label for=ns>Highest degree</label><select id=ns><option>Select...</option><option>High school</option><option>Bachelor's degree</option></select>
<div><div>How Did You Hear About Us?</div><div data-automation-id=multiSelectContainer><ul data-automation-id=selectedItemList id=chips></ul>
 <input id=hh aria-label="How Did You Hear About Us?" onclick="cats()"></div></div>
<script>function cats(){ if (document.getElementById('L2')) return; const u=document.createElement('ul'); u.id='L2'; u.setAttribute('role','listbox');
  const fill=(opts, leaf)=>{ u.innerHTML=''; for (const t of opts){ const li=document.createElement('li'); li.setAttribute('data-automation-id','promptOption'); li.textContent=t;
    li.onclick=(ev)=>{ ev.stopPropagation(); if (!leaf) { fill(['LinkedIn','Indeed'], true); return; }
      const c=document.createElement('li'); c.setAttribute('data-automation-id','selectedItem'); c.textContent=t; document.getElementById('chips').appendChild(c); u.remove(); }; u.appendChild(li); } };
  fill(['Job Board','Social Media'], false); document.body.appendChild(u); }</script>
</body>"""

# Run of 2026-11-21: a code split into six one-digit boxes (focus jumps to the first empty box and on after each digit),
# and a dropdown that closes on a pick and shows it late while another list of options stays on the page.
R3 = """<!doctype html><title>R3</title><body>
<div id=otp><input maxlength=1 aria-label="Enter verification code digit 1 of six"><input maxlength=1 aria-label="Enter verification code digit 2 of six"><input maxlength=1 aria-label="Enter verification code digit 3 of six"><input maxlength=1 aria-label="Enter verification code digit 4 of six"><input maxlength=1 aria-label="Enter verification code digit 5 of six"><input maxlength=1 aria-label="Enter verification code digit 6 of six"></div>
<script>const bx=[...document.querySelectorAll('[id=otp] input')];
bx.forEach((b,i)=>{ b.addEventListener('focus',()=>{ const f=bx.findIndex(x=>!x.value); if (f>=0 && f<i) bx[f].focus(); });
  b.addEventListener('input',()=>{ if (b.value && bx[i+1]) bx[i+1].focus(); }); });</script>
<ul><li role=option>Always shown A</li><li role=option>Always shown B</li></ul>
<button id=gd aria-haspopup=listbox aria-label="Gender" onclick="if(!document.getElementById('gl')){const u=document.createElement('ul');u.id='gl';u.setAttribute('role','listbox');
 for(const t of ['Male','Female','Decline']){const li=document.createElement('li');li.setAttribute('role','option');li.textContent=t;li.onclick=()=>{u.remove(); setTimeout(()=>{document.getElementById('gd').innerText=t;},900);};u.appendChild(li);} document.body.appendChild(u);}">Select</button>
</body>"""

# Workday-style upload: the real file input is hidden, a "Select files" button is shown, uploaded files are listed in a sibling.
WDFILE = """<!doctype html><title>WDFILE</title><body><main>
<div id=s1><div>Resume/CV</div><div><div><button id=sel type=button>Select files</button><input type=file id=h1 style="position:absolute;width:1px;height:1px;opacity:0"></div>
 <div id=list><div><span>resume.pdf</span> <button type=button aria-label="Delete resume.pdf">Delete</button></div></div></div></div>
<div id=s2><div>Cover letter</div><div><button id=sel2 type=button>Select files</button><input type=file id=h2 style="position:absolute;width:1px;height:1px;opacity:0"></div></div>
<p id=plain>Not a file slot</p>
<div id=s5><div><label>Please upload your college/university transcript.<span aria-hidden=true>*</span></label></div><div><div>Drop files here</div><div>or</div><button id=sel5 type=button>Select files</button><input type=file id=h5 style="position:absolute;width:1px;height:1px;opacity:0"></div>
 <div id=up5><div><span>x.pdf</span> <span>650 B</span> <span>Successfully Uploaded!</span> <button type=button aria-label="Delete x.pdf">Delete</button></div></div></div>
<div id=s3><div>Transcript</div><div><div><button id=sel3 type=button>Select files</button><input type=file id=h3 style="position:absolute;width:1px;height:1px;opacity:0"></div>
 <ul id=lst><li><span>Transcript upload</span> <button type=button>Remove</button></li></ul></div></div>
</main><nav><input id=navq aria-label="Site search"></nav></body>"""

# Custom widgets only --full lists: a role-less clickable div (with a nested span), a role=switch, a contenteditable box; not listed: a listbox button, two identical links, plain text.
FULL = """<!doctype html><title>FULL</title><body>
<div id=ca style="cursor:pointer" onclick="document.getElementById('out').innerText='CA-CLICKED'"><span id=cn>Pick me alpha</span></div>
<div id=sw role=switch aria-checked=false>Email updates</div>
<div id=ce contenteditable=true></div>
<button id=dd aria-haspopup=listbox style="cursor:pointer">Pick a country</button>
<a href="/dup" style="cursor:pointer">Same link</a> <a href="/dup" style="cursor:pointer">Same link</a>
<div id=plain>Just some text</div><div id=out>-</div></body>"""

T = Harness()
import answers as A  # noqa: E402  (after Harness: it points the answers files at the test folder)
A.set_current('https://jobright.ai/jobs/info/' + 'a' * 24, 'Test Co - Widget Intern')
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
    m = re.search(r'\n  e\d+ \| Degree \|[^\n]*', tab.dom('--refs'))
    T.check('inspector reports the react-select Degree as filled', m and m.group(0).strip().endswith('filled=True'), m.group(0) if m else dom[-300:])
    m = re.search(r'\n  Degree \| [^\n]*', dom)
    T.check('plain output lists the Degree field in the FIELDS format (label | type | required | filled)', m and m.group(0).strip().endswith('| True'), m.group(0) if m else dom[-300:])

    r2 = T.open(RUN2)
    rc, o = r2.act('upload', '--sel', '#dz', '--file', up)
    T.check('upload: a dropzone that clears its input but shows the file name counts as attached', rc == 0 and 'shows the file name' in o, o)
    rc, o = r2.act('upload', '--sel', '#dead', '--file', up)
    T.check('upload: no sign the page took the file is a failure (exit 1)', rc == 1 and 'no sign' in o, o)
    rc, o = r2.act('dropdown', '--label', 'Legally entitled to work', '--value', 'Yes')
    T.check('dropdown: option clicked but the field still shows the old answer fails (exit 1)', rc == 1 and 'still shows' in o, o)
    rc, o = r2.act('dropdown', '--label', 'Legally entitled to work', '--value', 'None of the above')
    T.check('dropdown: "No" is not taken as "None of the above" already set', 'already set' not in o, o)
    rc, o = r2.act('dropdown', '--label', 'Legally entitled to work', '--value', 'No')
    T.check('dropdown: the wanted answer already shown is left alone', rc == 0 and 'already set' in o, o)
    rc, o = r2.act('type', '--label', 'Year', '--value', '2028')
    T.check('date boxes: typing Year while the widget forces Month is refused with the whole-date hint', rc == 1 and 'would not let Year take focus' in o and r2.js("document.getElementById('yy').value") == '', o)
    rc, o = r2.act('type', '--label', 'Month', '--value', '05/2028')
    T.check('date boxes: the whole date typed into Month fills Month and Year', rc == 0 and r2.js("document.getElementById('mm').value + '|' + document.getElementById('yy').value") == '05|2028', o)
    rc, o = r2.act('type', '--label', 'Month', '--value', '092024')
    T.check('date boxes: typing another whole date replaces both boxes (no appended digits)', rc == 0 and r2.js("document.getElementById('mm').value + '|' + document.getElementById('yy').value") == '09|2024', o)
    rc, o = r2.act('type', '--label', 'Year', '--value', '2030')
    T.check('date boxes: one box can be retyped once the widget lets it take focus', rc == 0 and r2.js("document.getElementById('yy').value") == '2030', o)
    rc, o = r2.act('type', '--label', 'Available start date', '--value', '05/01/2028')
    T.check('native date input is set to the ISO date and read back', rc == 0 and r2.js("document.getElementById('nd').value") == '2028-05-01', o)
    rc, o = r2.act('type', '--label', 'Previous email', '--clear', '--value', '')
    T.check('type --clear --value "" empties a field and says so', rc == 0 and 'cleared: field now holds 0 chars' in o and r2.js("document.getElementById('prev').value") == '', o)
    rc, o = r2.act('type', '--label', 'Email', '--nth', '5', '--value', 'x')
    T.check('--nth past the last match is an error, not a silent fallback to the first', rc == 1 and 'out of range' in o and r2.js("document.getElementById('em1').value + document.getElementById('em2').value") == '', o)
    rc, o = r2.act('type', '--label', 'Email', '--value', 'jane.doe@example.com')
    T.check('two Email fields: the one not covered by another element is used', rc == 0 and r2.js("document.getElementById('em2').value") == 'jane.doe@example.com' and r2.js("document.getElementById('em1').value") == '' and '2 elements match' in o, o)
    rc, o = r2.act('check', '--label', 'Yes', '--near', 'visa sponsorship')
    T.check('Yes/No plain buttons: check clicks and verifies the selected class', rc == 0 and 'now checked' in o and r2.js("document.querySelectorAll('._active_q1').length") == 1, o)
    rc, o = r2.act('check', '--label', 'Yes', '--near', 'visa sponsorship')
    T.check('Yes/No plain buttons: an already selected answer is reported', rc == 0 and 'already checked' in o, o)
    rc, o = r2.act('check', '--near', 'authorized to work in Canada', '--nth', '1')
    T.check('--near alone finds the controls of that question', rc == 0 and r2.js("[...document.querySelectorAll('._active_q1')].map(b => b.innerText).join(',')") == 'Yes,No', o)
    rc, o = r2.act('check', '--label', 'No', '--near', 'question that is not on the page')
    T.check('--near text that is not on the page matches nothing (no guess)', rc == 1 and 'no visible element' in o, o)
    dom = r2.dom('--refs')
    T.check('inspector lists Yes/No button rows as questions with each option, its ref and the selected one',
            re.search(r'\n  - \| Do you require visa sponsorship now or in the future\? \| buttons[^\n]*\n      e\d+ \| Yes \[SELECTED\]\n      e\d+ \| No\n', dom)
            and re.search(r'legally authorized to work in Canada\? \| buttons[^\n]*\n      e\d+ \| Yes\n      e\d+ \| No \[SELECTED\]\n', dom), dom[-900:])

    plain = r2.dom()
    T.check('plain output lists Yes/No rows under CHOICE BUTTONS as `question | Yes [SELECTED] / No`',
            re.search(r'CHOICE BUTTONS[^\n]*\n(?:  [^\n]*\n)*?  Do you require visa sponsorship now or in the future\? \| Yes \[SELECTED\] / No\n', plain), plain[-900:])

    w = T.open(WDQ)
    rc, o = w.act('dropdown', '--label', 'require sponsorship', '--value', 'Yes')
    T.check('Workday question dropdown found by its plain-text question (hidden validation input beside it)', rc == 0 and w.js("document.getElementById('q1').innerText") == 'Yes', o)
    rc, o = w.act('dropdown', '--label', 'Select One', '--value', 'No')
    T.check('dropdown --label "Select One" (the placeholder) is refused with a hint', rc == 1 and 'placeholder' in o and w.js("document.getElementById('q2').innerText") == 'Select One', o)
    rc, o = w.act('dropdown', '--near', 'willing to travel', '--value', 'No')
    T.check('dropdown --near the question picks that question, not another one', rc == 0 and w.js("document.getElementById('q2').innerText") == 'No' and w.js("document.getElementById('q1').innerText") == 'Yes', o)
    rc, o = w.act('dropdown', '--label', 'Highest degree', '--value', "Bachelor's degree")
    T.check('dropdown on a native select chooses the option directly', rc == 0 and w.js("document.getElementById('ns').selectedOptions[0].text") == "Bachelor's degree", o)
    rc, o = w.act('dropdown', '--label', 'How Did You Hear About Us', '--value', 'Job Board')
    T.check('multiselect: a category that only opens a sub-list is not reported as chosen', rc == 1 and 'category' in o and w.js("document.getElementById('chips').children.length") == 0, o)
    w.js("document.getElementById('L2') && document.getElementById('L2').remove()")
    rc, o = w.act('dropdown', '--label', 'How Did You Hear About Us', '--value', 'Job Board|LinkedIn')
    T.check('multiselect: category then option adds the chip and verifies it', rc == 0 and w.js("document.getElementById('chips').innerText") == 'LinkedIn', o)
    w.js("document.getElementById('hh').value = 'linked'")
    rc, o = w.act('dropdown', '--label', 'How Did You Hear About Us', '--value', 'Job Board|Indeed')
    T.check('multiselect: search text in the box is not mistaken for the chosen answer', 'already set' not in o, o)
    rc, o = w.act('type', '--label', 'Password', '--value', 'Secret-Pass-123')
    dom = w.dom('--answers')
    T.check('cdp_dom --answers prints each question with the value it shows (Workday question text, native select, chips)',
            "Will you now or in the future require sponsorship for employment visa status? = 'Yes'" in dom
            and "Highest degree = \"Bachelor's degree\"" in dom and "How Did You Hear About Us? = 'LinkedIn" in dom, dom[dom.find('ANSWERS'):][:900])
    raw = open(A.files()[0]).read() if A.files() else ''
    rows = [__import__('json').loads(l) for l in raw.splitlines()]
    T.check('answers file holds the values set with dropdown (label, wanted, shown)',
            any(r['kind'] == 'set' and r.get('cmd') == 'dropdown' and 'require sponsorship' in r.get('label', '') and r.get('shown') == 'Yes' for r in rows), raw[:600])
    T.check('answers file holds a snapshot of the page', any(r['kind'] == 'snapshot' and len(r.get('fields', [])) >= 4 for r in rows), raw[-600:])
    T.check('a typed password is never written to the answers file or printed', 'Secret-Pass-123' not in raw and 'Secret-Pass-123' not in dom)
    sh = __import__('subprocess').run([sys.executable, config.script('answers.py'), 'show', 'Test Co'],
                                      capture_output=True, text=True, env=T.env).stdout
    T.check('answers.py show prints the listing with its answers', 'Test Co - Widget Intern' in sh and 'SET' in sh and 'PAGE' in sh, sh[:600])

    r3 = T.open(R3)
    rc, o = r3.act('type', '--label', 'Enter verification code digit 1 of six', '--value', '482913')
    T.check('code split into six boxes: the whole code typed on the first box fills every box', rc == 0 and r3.js("[...document.querySelectorAll('[id=otp] input')].map(x=>x.value).join('')") == '482913', o)
    rc, o = r3.act('dropdown', '--label', 'Gender', '--value', 'Male')
    T.check('dropdown that closes and shows the pick late is not taken for a category (other options on the page)', rc == 0 and 'category' not in o and r3.js("document.getElementById('gd').innerText") == 'Male', o)

    # dropdown --ref --list leaves the list open and prints each option with a ref; the pick is a click --ref
    dd = T.open(DDREF)
    q = json.loads(dd.dom('--json'))['questions']
    ref = next(x['ref'] for x in q if x['type'] == 'dropdown')
    rc, o = dd.act('dropdown', '--ref', ref, '--list')
    m = re.search(r'\n  (e\d+) \| Mobile', o)
    T.check('dropdown --ref --list prints the options with refs and leaves the list open', rc == 0 and m and 'left open' in o, o)
    rc, o = dd.act('click', '--ref', m.group(1)) if m else (1, 'no option ref')
    T.check('an option picked by click --ref', rc == 0 and dd.js("document.getElementById('dd').innerText") == 'Mobile', o)
    rc, o = dd.act('dropdown', '--ref', ref, '--list', '--json')
    line = next((l for l in o.splitlines() if l.startswith('{')), '{}')
    d = json.loads(line)
    T.check('dropdown --list --json prints one JSON line: all options with refs, original case, list left open',
            rc == 0 and [x['text'] for x in d.get('options', [])] == ['Home', 'Mobile', 'Work'] and d.get('n') == 3 and d.get('left_open') is True
            and all(re.match(r'^e\d+$', x['ref']) for x in d['options']), o)

    dd2 = T.open(DDREF)
    rc, o = dd2.act('dropdown', '--sel', '#dd', '--list')
    T.check('dropdown --list (no --ref) prints `options (N): [...]` with no refs and leaves nothing open (old behaviour)',
            rc == 0 and re.search(r'options \(3\): \[.*Mobile', o) and 'left open' not in o and not re.search(r'\n  e\d+ \|', o), o)

    wf = T.open(WDFILE)
    jq = json.loads(wf.dom('--json', '--answers'))['questions']
    fq = [q for q in jq if q['type'] == 'file']
    T.check('file question: uploaded file listed beside the drop zone is shown and counts as filled',
            len(fq) == 4 and fq[0]['filled'] and 'resume.pdf' in json.dumps(fq[0]) and not fq[1]['filled'] and fq[3]['filled'], fq)
    tq = next((q for q in fq if 'transcript' in q['label'] and 'x.pdf' in q.get('value', '')), None)
    T.check('file question: label is the question text (no star, no uploaded-file text), required, filled, value is the file name',
            tq and tq['label'] == 'Please upload your college/university transcript' and tq['required'] and tq['filled'], fq)
    T.check('questions inside nav/header chrome are left out', not any('Site search' in q['label'] for q in jq), jq)
    wf.dom('--json')
    btn = wf.js("document.getElementById('sel').getAttribute('data-agent-ref') || ''")
    if not btn:  # the button is not listed as a question: give it a ref the way the inspector does
        btn = 'e88888'; wf.js("document.getElementById('sel').setAttribute('data-agent-ref', 'e88888')")
    rc, o = wf.act('upload', '--ref', btn, '--file', up)
    T.check('upload --ref on the "Select files" button uploads into its hidden input',
            rc == 0 and wf.js("document.getElementById('h1').files.length") == 1 and 'file input' in o, o)
    pref = wf.js("(() => { const p = document.getElementById('plain'); p.setAttribute('data-agent-ref', 'e99999'); return 'e99999'; })()")
    rc, o = wf.act('upload', '--ref', pref, '--file', up)
    T.check('upload --ref on an element with no file input nearby errors clearly', rc == 1 and 'is not a file slot' in o, o)

    x = T.open(url=srv.url('/outer'), wait=2.5)
    T.check('test setup: the embed iframe really is cross-origin', x.js("document.getElementById('gh').contentDocument === null") is True)
    dom = x.dom()
    T.check('inspector reads fields inside a cross-origin iframe', 'Legal first name [in iframe localhost]' in dom and 'Submit application [in iframe localhost]' in dom, dom[-600:])
    jq = json.loads(x.dom('--json'))['questions']
    fref = next((q['ref'] for q in jq if q['label'] == 'Legal first name'), '')
    T.check('refs in an iframe carry the frame prefix', re.match(r'^f\d+:e\d+$', fref), jq)
    rc, o = x.act('type', '--ref', fref, '--value', 'Bea')
    T.check('type by a frame ref (f<K>:eN) into a cross-origin iframe field', rc == 0 and x.js("document.getElementById('xn').value", 'localhost') == 'Bea', o)
    wrong = 'f%d:%s' % (int(fref.split(':')[0][1:]) + 7, fref.split(':')[1])  # the frame number is stale: the ref is searched in every frame
    rc, o = x.act('type', '--ref', wrong, '--value', 'Cy', '--clear')
    T.check('a ref whose frame number is stale is still found in another frame', rc == 0 and x.js("document.getElementById('xn').value", 'localhost') == 'Cy', o)
    rc, o = x.act('type', '--label', 'Legal first name', '--value', 'Ann', '--clear')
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
    x.js("document.cookie = 'sess=1; path=/'")
    rc, o = x.act('cookies', '--clear', '127.0.0.1')
    T.check('cookies --clear deletes that site\'s cookies', rc == 0 and 'deleted 1 cookie' in o and x.js('document.cookie') == '', o)
    dom = x.dom('--text')
    T.check('inspector prints validation messages and the text of a cross-origin iframe',
            'ERROR / VALIDATION MESSAGES SHOWN:\n  Resume is required [in iframe localhost]' in dom and 'PAGE TEXT [in iframe localhost]' in dom, dom[-900:])
    fu = T.open(FULL)
    norm = fu.dom('--refs')
    T.check('normal --refs read has no OTHER INTERACTIVE section', 'OTHER INTERACTIVE' not in norm, norm)
    full = fu.dom('--refs', '--full')
    sect = full.split('OTHER INTERACTIVE ELEMENTS')[-1] if 'OTHER INTERACTIVE' in full else ''
    rows = [l for l in sect.splitlines()[1:] if l.strip()]
    T.check('--full lists the pointer div once (nested span not listed apart)', sum('alpha' in l for l in rows) == 1 and not any(l.split('|')[1].strip() == 'Pick me alpha' and 'span' in l for l in rows), sect)
    T.check('--full lists the switch with its state and the contenteditable box', any('Email updates' in l and 'switch' in l and 'checked=false' in l for l in rows) and any('(no text)' in l for l in rows), sect)
    T.check('--full leaves out a listbox dropdown button and duplicate links (listed once as clickables)',
            'Pick a country' not in sect and 'Same link' not in sect and full.split('OTHER INTERACTIVE')[0].count('Same link | a |') == 1, full)
    T.check('--full leaves plain text out', 'Just some text' not in sect, sect)
    ca = next((l.split('|')[0].strip() for l in rows if 'alpha' in l), '')
    T.check('--full rows carry refs', re.match(r'^e\d+$', ca) is not None and all(re.match(r'^e\d+ ', l.strip()) for l in rows), sect)
    T.check('--json --full has others', len(json.loads(fu.dom('--json', '--refs', '--full')).get('others', [])) == 3, '')
    rc, o = fu.act('click', '--ref', ca)
    T.check('click --ref works on a listed custom element', rc == 0 and fu.js("document.getElementById('out').innerText") == 'CA-CLICKED', o)
    T.check('browser still up and no tab closed by the tools', T.page_count() == T.before + 9)
finally:
    srv.stop()
    T.finish()
