#!/usr/bin/env python3
"""Self test for the basic cdp_act.py commands on a throwaway page (own headless Firefox; see selftest_lib.py)."""
import os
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
    T.check('browser still up and no tab closed by the tools', T.page_count() == T.before + 1)
    # A dialog that opens while no command runs is answered by the browser daemon and reported by the next command.
    T.open('<title>ALERTS</title><script>setTimeout(() => alert("hi"), 200)</script>')
    rc, out = tab.act('tabs')
    T.check('a dialog opened between commands is answered and reported', rc == 0 and 'DIALOG (opened between commands)' in out and 'ALERTS' in out, out)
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
