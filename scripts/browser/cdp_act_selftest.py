#!/usr/bin/env python3
"""Self test for the basic cdp_act.py commands on a throwaway page (own headless Firefox; see selftest_lib.py)."""
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from selftest_lib import Harness  # noqa: E402

HTML = """<!doctype html><html><head><title>CDP SELFTEST</title></head><body>
<h1>Selftest form</h1>
<label for=em>Email address</label><input id=em type=email>
<label for=fn>First name</label><input id=fn type=text>
<label for=co>Country</label><select id=co><option>United States</option><option>Canada</option></select>
<label><input id=ag type=checkbox> I agree to terms</label>
<input id=up type=file>
<button id=b1 onclick="document.getElementById('out').innerText='CLICKED-1'">Save draft</button>
<button id=dis disabled>Disabled one</button>
<button id=cf onclick="document.getElementById('out').innerText = confirm('Submit now?') ? 'CONFIRMED' : 'CANCELLED'">Submit with confirm</button>
<a id=ln href="https://example.com/job/42" target=_blank>Original Job Post</a>
<div id=out>nothing</div>
<div style="height:2500px">spacer</div>
<button id=far onclick="document.getElementById('out').innerText='CLICKED-FAR'">Apply now far below</button>
<div style="height:600px">end</div>
<div id=cover style="position:fixed;left:0;top:0;width:100%;height:100%;display:none;background:rgba(0,0,0,.2)"></div>
</body></html>"""

# Refs, grouped questions, the clickable filter and the repeat guard: five identical Yes/No rows, nav and footer links.
ROWS = """<div><p>Question 1?</p><div><button type=button onclick="pick(this)">Yes</button><button type=button onclick="pick(this)">No</button></div></div>
<div><p>Question 2?</p><div><button type=button onclick="pick(this)">Yes</button><button type=button onclick="pick(this)">No</button></div></div>
<div><p>Question 3?</p><div><button type=button onclick="pick(this)">Yes</button><button type=button onclick="pick(this)">No</button></div></div>
<div><p>Question 4?</p><div><button type=button onclick="pick(this)">Yes</button><button type=button onclick="pick(this)">No</button></div></div>
<div><p>Question 5?</p><div><button type=button onclick="pick(this)">Yes</button><button type=button onclick="pick(this)">No</button></div></div>
"""
NEWQ = """<!doctype html><title>NEWQ</title><form>
<label for=sel>Province</label><select id=sel><option>Alberta</option><option selected>British Columbia</option></select>
<label for=ms>Skills</label><select id=ms multiple><option>A</option><option selected>B</option><option selected>C</option></select>
<label for=cb>City</label><input id=cb role=combobox aria-autocomplete=list>
<label for=hp>Leave empty, robots only</label><input id=hp>
<label for=cv>Resume</label><div><input id=cv type=file><span>cv_final.pdf</span></div></form>"""
REFS = """<!doctype html><title>REFS</title><body>
<header><a href="/home">Home nav</a> <a href="/about">About us</a></header>
<form>
<label for=nm>Full name</label><input id=nm>
""" + ROWS + """<a href="/help">Form help</a>
<button type=button id=noop>Do nothing</button>
<button type=submit onclick="return false">Submit</button>
</form>
<footer><a href="/terms">Terms</a> <a href="/careers">Careers footer</a></footer>
<script>window.picked = [];
function pick(b){ const rows = [...document.querySelectorAll('form > div')]; const i = rows.indexOf(b.closest('form > div'));
  window.picked[i] = b.innerText; for (const x of b.parentElement.children) x.classList.remove('_active_q1'); b.classList.add('_active_q1'); }</script>
</body>"""

T = Harness()
tab = T.open(HTML)
tmpd = tempfile.mkdtemp(dir=T.tmp)
try:
    rc, out = tab.act('type', '--label', 'Email address', '--value', 'jane.doe@example.com')
    T.check('type email with @', tab.js("document.getElementById('em').value") == 'jane.doe@example.com', out)
    T.check('typed value not echoed', 'jane.doe' not in out, out)
    tab.act('type', '--label', 'First name', '--value', 'Jane')
    rc, out = tab.act('type', '--label', 'First name', '--value', 'Janet', '--clear')
    T.check('clear and retype', tab.js("document.getElementById('fn').value") == 'Janet', out)
    rc, out = tab.act('select', '--label', 'Country', '--value', 'Canada')
    T.check('select option', tab.js("document.getElementById('co').value") == 'Canada', out)
    rc, out = tab.act('check', '--label', 'I agree to terms')
    T.check('check box', tab.js("document.getElementById('ag').checked") is True, out)
    rc, out = tab.act('check', '--label', 'I agree to terms', '--off')
    T.check('uncheck box', tab.js("document.getElementById('ag').checked") is False, out)
    rc, out = tab.act('click', '--text', 'Save draft')
    T.check('click button by text', tab.js("document.getElementById('out').innerText") == 'CLICKED-1', out)
    rc, out = tab.act('click', '--text', 'Apply now far below')
    T.check('click button far below (auto scroll)', tab.js("document.getElementById('out').innerText") == 'CLICKED-FAR', out)
    rc, out = tab.act('href', '--text', 'Original Job Post')
    T.check('href prints link target', 'https://example.com/job/42' in out and '_blank' in out, out)
    rc, out = tab.act('click', '--text', 'Disabled one')
    T.check('disabled button: warning and error, no hang', rc == 1 and 'disabled' in out, out)
    tab.js("(document.getElementById('cover').style.display = 'block', 1)")
    rc, out = tab.act('click', '--text', 'Save draft')
    T.check('covered button: error names the cover', rc == 1 and 'covers the target' in out, out)
    tab.js("(document.getElementById('cover').style.display = 'none', 1)")
    rc, out = tab.act('scroll', 'top')
    T.check('scroll top', tab.js('Math.round(scrollY)') == 0, out)
    rc, out = tab.act('scroll', '400')
    T.check('scroll wheel 400', 300 <= tab.js('Math.round(scrollY)') <= 500, out)
    rc, out = tab.act('scroll', 'bottom')
    T.check('scroll bottom', tab.js('scrollY + innerHeight >= document.documentElement.scrollHeight - 2') is True, out)
    up = os.path.join(tmpd, 'upload_test.txt')
    open(up, 'w').write('hello')
    rc, out = tab.act('upload', '--sel', '#up', '--file', up)
    T.check('upload file', tab.js("document.getElementById('up').files.length") == 1, out)
    rc, out = tab.act('key', 'Tab')
    T.check('key press runs', rc == 0, out)
    shot = os.path.join(tmpd, 'shot.png')
    rc, out = tab.act('shot', shot)
    T.check('screenshot saved', os.path.exists(shot) and os.path.getsize(shot) > 2000, out)
    rc, out = tab.act('wait', '--text', 'CLICKED-FAR', '--timeout', '3')
    T.check('wait for text', rc == 0, out)
    rc, out = tab.act('wait', '--text', 'never appears', '--timeout', '1')
    T.check('wait times out with exit 3', rc == 3, out)
    rc, out = tab.act('click', '--text', 'No such button')
    T.check('missing element gives clear error', rc == 1 and 'no visible element' in out, out)
    rc, out = tab.act('click', '--text', 'Submit with confirm')
    T.check('a confirm dialog opened by a click is accepted and reported', 'DIALOG' in out and tab.js("document.getElementById('out').innerText") == 'CONFIRMED', out)
    rc, out = tab.act('tabs')
    T.check('tabs lists test tab', 'CDP SELFTEST' in out, out)
    # --- refs, questions, filter, JSON, repeat guard (own page) ---
    rf = T.open(REFS)
    j1 = json.loads(rf.dom('--json'))
    j2 = json.loads(rf.dom('--json'))
    refs1 = [q['ref'] for q in j1['questions']] + [o['ref'] for q in j1['questions'] for o in q['options']] + [a['ref'] for a in j1['actions']]
    refs2 = [q['ref'] for q in j2['questions']] + [o['ref'] for q in j2['questions'] for o in q['options']] + [a['ref'] for a in j2['actions']]
    T.check('refs are the same across two inspections', refs1 == refs2 and len([r for r in refs1 if r]) >= 12 and len(set(r for r in refs1 if r)) == len([r for r in refs1 if r]), (refs1, refs2))
    T.check('--json has the documented keys',
            set(j1) == {'url', 'title', 'questions', 'actions', 'errors', 'captcha'}
            and all(set(q) - {'trap', 'multiple', 'popup'} == {'ref', 'label', 'type', 'required', 'filled', 'invalid', 'options'} for q in j1['questions'])
            and all(set(a) == {'ref', 'text', 'tag', 'disabled', 'in_viewport'} for a in j1['actions'])
            and all(set(o) == {'ref', 'text', 'selected'} for q in j1['questions'] for o in q['options']), j1)
    T.check('refs are digits after e, from a random per-page start (an old page\'s refs do not repeat)',
            all(re.match(r'^e\d{4,5}$', r) for r in refs1 if r), refs1)
    jv = json.loads(rf.dom('--json', '--answers'))
    T.check('--json --answers adds a value to the questions', all('value' in q for q in jv['questions']) and 'value' not in j1['questions'][0], jv['questions'][:2])
    rows = [q for q in j1['questions'] if q['type'] == 'buttons']
    T.check('five Yes/No rows are five questions with two option refs each', len(rows) == 5 and all(len(q['options']) == 2 for q in rows), rows)
    for i, q in enumerate(rows):
        rf.act('click', '--ref', q['options'][i % 2]['ref'])   # row 0 Yes, row 1 No, row 2 Yes ...
    T.check('five identical Yes/No rows are each answered by ref', rf.js('window.picked.join(",")') == 'Yes,No,Yes,No,Yes', rf.js('window.picked.join(",")'))
    jv = json.loads(rf.dom('--json', '--answers'))
    T.check('the inspector shows the chosen options', [q['value'] for q in jv['questions'] if q['type'] == 'buttons'] == ['Yes', 'No', 'Yes', 'No', 'Yes'], jv['questions'])
    nm = next(q['ref'] for q in j1['questions'] if q['label'] == 'Full name')
    rc, out = rf.act('type', '--ref', nm, '--value', 'Ann Lee')
    T.check('type by ref', rc == 0 and rf.js("document.getElementById('nm').value") == 'Ann Lee', out)
    txt = rf.dom('--refs')
    T.check('--refs lists QUESTIONS with refs and hides the footer and nav links',
            'QUESTIONS' in txt and re.search(r'\n  e\d+ \| Full name \| text \| required=False \| filled=True', txt)
            and 'Form help' in txt and 'Submit' in txt and 'Careers footer' not in txt and 'Home nav' not in txt
            and re.search(r'\+\d+ other links/clickables hidden \(--refs --all to list\)', txt), txt)
    allt = rf.dom('--refs', '--all')
    T.check('--refs --all lists the hidden links too', 'Careers footer' in allt and 'Home nav' in allt and 'hidden (--refs --all' not in allt, allt)
    old = rf.dom()
    T.check('plain output is the old report: unfiltered CLICKABLE ELEMENTS without refs, FIELDS, CHOICE BUTTONS',
            'QUESTIONS' not in old and 'CLICKABLE ELEMENTS (text | tag | in_viewport | disabled | x,y | scroll_needed_px | href), all visible ones, unfiltered:' in old
            and 'Careers footer |' in old and 'Home nav |' in old and 'hidden (--' not in old
            and 'FIELDS (label | type | required | filled):' in old and re.search(r'\n  Full name \| text \| False \| True', old)
            and re.search(r'CHOICE BUTTONS \(question \| options;.*\n  .* \| Yes \[SELECTED\] / No\n', old) and not re.search(r'\n  e\d+ \|', old), old)
    # repeat guard: the 3rd identical action with no change warns, the first two do not
    noop = next(a['ref'] for a in j1['actions'] if a['text'] == 'Do nothing')
    outs = [rf.act('click', '--ref', noop)[1] for _ in range(3)]
    T.check('repeat guard warns on the 3rd identical no-change action only', 'WARNING: same action 3 times' in outs[2] and not any('WARNING: same action' in o for o in outs[:2]), outs)
    # question kinds: native select with its options, multiple, combobox, trap, file with the attached file's name
    nq = T.open(NEWQ)
    by = {q['label'][:8]: q for q in json.loads(nq.dom('--json', '--answers', '--no-save'))['questions']}
    sel, ms = by['Province'], by['Skills']
    T.check('a native select lists its options with the selected one, no refs needed',
            sel['type'] == 'select' and [(o['text'], o['selected']) for o in sel['options']] == [('Alberta', False), ('British Columbia', True)]
            and sel['value'] == 'British Columbia' and not sel.get('multiple') and ms['multiple'] is True and ms['value'] == 'B, C', (sel, ms))
    T.check('an input with role=combobox is a combobox, a robots-only field is a trap', by['City']['type'] == 'combobox' and by['Leave em']['trap'] is True and 'trap' not in sel, by)
    T.check('a file question shows the name of the attached file', by['Resume']['type'] == 'file' and by['Resume']['value'] == 'cv_final.pdf' and by['Resume']['filled'] is True, by['Resume'])
    # a ref the page no longer has
    rf.js("(document.getElementById('nm').remove(), 1)")
    rc, out = rf.act('type', '--ref', nm, '--value', 'x')
    T.check('a stale ref exits 2 with a clear message', rc == 2 and ('ERROR: ref %s is gone (the page changed); run cdp_dom.py --refs again' % nm) in out, out)
    T.check('browser still up and no tab closed by the tools', T.page_count() == T.before + 3)
    # A dialog that opens while no command runs is answered by the browser daemon and reported by the next command.
    T.open('<title>ALERTS</title><script>setTimeout(() => alert("hi"), 200)</script>')
    rc, out = tab.act('tabs')
    T.check('a dialog opened between commands is answered and reported', rc == 0 and 'DIALOG (opened between commands)' in out and 'ALERTS' in out, out)
    # look / at / focus / type-text / has-link: the screenshot-and-position commands, all in page CSS pixels.
    lk = T.open('<title>LOOK</title><body style="margin:0"><input id=pos style="position:absolute;left:100px;top:50px;width:200px;height:30px">'
                '<a href="https://example.com/next">next page</a></body>')
    shot = os.path.join(tmpd, 'look.png')
    rc, out = lk.act('look', shot)
    info = json.loads(out.strip().splitlines()[-1]) if rc == 0 else {}
    T.check('look saves a viewport PNG and prints its CSS size and scroll',
            rc == 0 and os.path.getsize(shot) > 0 and info.get('w', 0) > 300 and info.get('y') == 0 and info.get('path') == shot, out)
    rc, out = lk.act('at', '--xy', '150', '60')
    T.check('at names the element under a point', rc == 0 and '"tag": "input"' in out.replace("'", '"'), out)
    lk.js("(document.getElementById('pos').focus(), 1)")
    rc, out = lk.act('type-text', '--value', 'hello')
    T.check('type-text types at the focus', lk.js("document.getElementById('pos').value") == 'hello', out)
    rc, out = lk.act('focus')
    T.check('focus reports the focused field', rc == 0 and 'input' in out, out)
    lk.js("(document.body.insertAdjacentHTML('beforeend', '<button id=sb style=\"position:absolute;left:400px;top:50px\" onclick=\"window.sent=1\">Submit application</button>'), 1)")
    rc, out = lk.act('click', '--text', 'Submit application', '--deny', r'\bsubmit\b')
    rc2, out2 = lk.act('click', '--xy', '420', '60', '--deny', r'\bsubmit\b')
    T.check('click --deny refuses a matching target, by text and by position, and clicks nothing',
            rc == 3 and rc2 == 3 and 'REFUSED' in out and 'REFUSED' in out2 and lk.js('window.sent || 0') == 0, (out, out2))
    rc, out = lk.act('click', '--text', 'Submit application', '--deny', r'\bnext\b')
    T.check('click --deny lets other targets through', rc == 0 and lk.js('window.sent || 0') == 1, out)
    rc, out = lk.act('has-link', 'https://example.com/next')
    rc2, out2 = lk.act('has-link', 'https://example.com/other')
    T.check('has-link: 0 for a link on the page, 1 otherwise', rc == 0 and rc2 == 1, (out, out2))
    # reload: the way out of a hung page. A served page (not set content) so the reload loads it again.
    from selftest_lib import Server
    srv = Server({'/form': '<title>RELOADME</title><label for=r1>Nickname</label><input id=r1>'})
    try:
        rt = T.open(url=srv.url('/form'))
        rt.act('type', '--label', 'Nickname', '--value', 'abc')
        rc, out = rt.act('reload')
        T.check('reload reloads the page: typed value gone, state line printed',
                rc == 0 and 'RELOADME' in out and rt.js("document.getElementById('r1').value") == '', out)
    finally:
        srv.stop()
finally:
    T.finish()
