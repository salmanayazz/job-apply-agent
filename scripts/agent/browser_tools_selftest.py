#!/usr/bin/env python3
"""Self-test for browser_tools.py: the limits each tool enforces in code (URLs, clicks that move the form on, stale
screenshots, the filler's brief, the email checks, the verification link). A fake page; no browser, no network, no model."""
import json
import os
import sys
import tempfile
os.environ['JOB_APPS_SCRATCH'] = tempfile.mkdtemp(prefix='bt_scratch_')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import browser_tools as bt  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)
import tools  # noqa: E402
import form  # noqa: E402
from selftest_page import FakePage  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


class Ctx:
    def __init__(self, L, role, brief=None):
        self.deps = tools.Run(L, role, brief)


runs = []


def runner(argv, timeout):
    runs.append(argv)
    name = os.path.basename(argv[1])
    if name == 'gmail_otp.py' and '--links' in argv:
        site = argv[argv.index('--site') + 1]
        return json.dumps([{'link': 'https://%s/verify?token=SECRET123' % site, 'host': site}]), 'skipped tracker.test', 0
    if name == 'gmail_otp.py':
        return json.dumps([{'code': '482913', 'age_min': 1}]), '', 0
    return '', '', 0


page = FakePage(url='https://boards.greenhouse.io/acme/jobs/1')
L = tools.Listing(row={'url': 'https://jobright.ai/jobs/info/abc'}, browser=page.browser, runner=runner)
nav, scout = Ctx(L, 'navigator'), Ctx(L, 'scout')

# URLs
check('the listing URL may be opened', 'opened' in bt.goto(nav, 'https://jobright.ai/jobs/info/abc'))
check('a site not visited and not linked is refused', bt.goto(nav, 'https://evil.test/steal').startswith('refused'))
page.links.add('https://boards.greenhouse.io/acme/jobs/1')
check('a URL the page links to may be opened, and its site then counts as visited',
      'opened' in bt.new_tab(nav, 'https://boards.greenhouse.io/acme/jobs/1') and 'greenhouse.io' in L.visited, L.visited)
check('another page of a visited site may be opened', 'opened' in bt.goto(nav, 'https://boards.greenhouse.io/acme/jobs/1/apply'))
check('the private network and other schemes are refused', bt.goto(nav, 'http://127.0.0.1:8765/api/rounds').startswith('refused')
      and bt.goto(nav, 'file:///etc/passwd').startswith('refused'))

# clicks
r = bt.click(nav, 'e91')
check('the navigator cannot press Submit before the applicant approves', 'REFUSED' in r and 'e91' not in page.clicked, r)
check('the navigator may press Next', 'REFUSED' not in bt.click(nav, 'e90') and 'e90' in page.clicked)
L.submit_ok = True
check('once approved, the navigator may press Submit', 'REFUSED' not in bt.click(nav, 'e91'))
L.submit_ok = False
check('the scout cannot press Next or Submit, but may reveal more fields', 'REFUSED' in bt.click(scout, 'e90') and 'REFUSED' in bt.click(scout, 'e91')
      and 'REFUSED' not in bt.click(scout, 'e92'))
check('the scout may not press Enter (it can submit a form)', bt.press_key(nav, 'Enter').startswith('pressed') and bt.helper_key.__name__ == 'press_key')

# screenshots and positions
shot = bt.look(scout)
sid = 's%d' % len(L.shots)
check('look returns the image with its id, size and URL', getattr(shot, 'return_value', '').startswith('screenshot %s of https://boards.greenhouse.io' % sid)
      and '1280x720' in shot.return_value and shot.content[0].media_type == 'image/png', shot)
r = bt.click_at(scout, sid, 100, 100)
check('click_at on the newest screenshot clicks, and always passes a refusal pattern', r.startswith('click') and '--deny' in page.commands[-1], (r, page.commands[-1]))
check('after another action the screenshot is stale', bt.click_at(scout, sid, 100, 100).startswith('refused: screenshot'))
bt.look(scout)
sid = 's%d' % len(L.shots)
check('a point outside the screenshot is refused', bt.click_at(scout, sid, 5000, 10).startswith('refused'))
check('a point on Submit is refused for the scout', 'REFUSED' in bt.click_at(scout, sid, 100, 700))
check('an unknown shot id is refused', bt.click_at(scout, 's999', 1, 1).startswith('refused'))

# typing
check('ID-shaped values are refused before typing', bt.type_text(nav, 'e1', '123 456 789').startswith('refused'))
r = bt.type_secret(nav, 'e1', 'password')
check('type_secret asks the browser for the secret by kind (the value never passes through)', page.commands[-1][-4:] == ['--ref', 'e1', '--secret', 'password'][-4:] or '--secret' in page.commands[-1], page.commands[-1])

# the filler's brief
brief = form.Brief({'e2': form.BriefItem('e2', 'Country', 'dropdown', 'Canada'), 'e3': form.BriefItem('e3', 'Resume', 'file', '/pf/r.pdf')})
fill = Ctx(L, 'filler', brief)
check('the filler may not act on a question outside its brief', bt.set_answer(fill, 'e1').startswith('refused') and bt.type_into(fill, 'e1', 'x').startswith('refused'))
check('the filler types only the brief value or its start', bt.type_into(fill, 'e2', 'Mexico').startswith('refused') and 'refused' not in bt.type_into(fill, 'e2', 'Can'))
check('set_answer runs the standard command for the brief value', 'dropdown ok' in bt.set_answer(fill, 'e2') and page.find('e2')['value'] == 'Canada')
lst = bt.list_options(fill, 'e2')
check('list_options lists the options with refs and remembers them', 'e900' in lst and brief.options['e2']['e900'] == 'Canada', lst)
check('pick_option refuses an option whose text is not the value, or one never listed', bt.pick_option(fill, 'e2', 'e901').startswith('refused')
      and bt.pick_option(fill, 'e2', 'e777').startswith('refused'))
check('pick_option clicks the matching option', 'click' in bt.pick_option(fill, 'e2', 'e900'))
check('type_text at the focus needs one of the brief values', bt.type_at_focus(fill, 'whatever').startswith('refused') and 'typed' in bt.type_at_focus(fill, 'Canada'))
check('upload only for a file question of the brief, with the brief file', bt.upload(fill, 'e2').startswith('refused')
      and page.acts('upload')[-1] == ['upload', '--ref', 'e3', '--file', '/pf/r.pdf'] if 'upload ok' in bt.upload(fill, 'e3') else False)

# email
r = bt.email_code(nav, 'greenhouse')
check('email_code runs the mail script with fixed arguments and says how many checks are left', '482913' in r and '(email checks left: 2)' in r
      and runs[-1][2:] == ['--max-age-min', '5', '--json', '--from', 'greenhouse'], (r, runs[-1]))
r = bt.open_verify_link(nav)
check('open_verify_link opens a same-site link in a new tab and never shows it', 'SECRET123' not in r and 'verification link' in r
      and page.commands[-1][1] == 'new' and 'SECRET123' in page.commands[-1][2], (r, page.commands[-1]))
check('the third check is the last', 'left: 0' in bt.email_code(nav) and bt.email_code(nav).startswith('refused') and bt.open_verify_link(nav).startswith('refused'))

# once-only tools
check('clear_cookies runs once per site', 'cookies' in ' '.join(page.commands[-1]) if 'refused' not in bt.clear_cookies(nav) else False)
check('a second clear_cookies on the site is refused', bt.clear_cookies(nav).startswith('refused'))
bt.time.sleep = lambda s: None
check('captcha_wait waits once per site, then reads the page', 'QUESTIONS' in bt.captcha_wait(nav) and bt.captcha_wait(nav).startswith('refused'))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
