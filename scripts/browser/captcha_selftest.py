#!/usr/bin/env python3
"""Self test for cdp_dom.py's CAPTCHA report: a CAPTCHA frame counts as SHOWN only when a person would see it.
Invisible CAPTCHAs (hCaptcha, reCAPTCHA) keep their challenge frame parked far off-screen, or show only a badge,
until a submit triggers them; agents used to read those frames' hidden 'Please try again' text and stop.
Own headless Firefox by default (see selftest_lib.py)."""
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from selftest_lib import Harness, Server  # noqa: E402

CHALLENGE = '<!doctype html><body><div>Please try again.</div><button>Verify</button></body>'
BADGE = '<!doctype html><body>protected by captcha</body>'

# The paths only need 'captcha' in them: cdp_dom matches CAPTCHA services by frame URL.
PARKED = """<!doctype html><title>PARKED</title><body>
<label for=em>Email</label><input id=em type=email><button>Next</button>
<div style="position:absolute;top:-10000px;left:-10000px"><iframe src="/hcaptcha/challenge" style="width:400px;height:580px"></iframe></div>
<iframe src="/hcaptcha/checkbox-invisible" style="width:300px;height:70px"></iframe>
<iframe src="/hcaptcha/challenge2" style="width:400px;height:580px;visibility:hidden"></iframe>
</body>"""

SHOWN = """<!doctype html><title>SHOWN</title><body>
<label for=em>Email</label><input id=em type=email><button>Next</button>
<div style="position:absolute;top:-10000px"><iframe src="/hcaptcha/challenge" style="width:400px;height:580px"></iframe></div>
<iframe src="/recaptcha/api2/bframe" style="width:400px;height:580px"></iframe>
</body>"""

# A visible checkbox widget (ticked or not, cdp_dom cannot tell): reported SHOWN; the rule then waits and tries Next/Submit.
WIDGET = """<!doctype html><title>WIDGET</title><body>
<iframe src="/hcaptcha/checkbox" style="width:303px;height:78px"></iframe>
<button>Submit</button>
</body>"""

T = Harness()
srv = Server({'/parked': PARKED, '/shown': SHOWN, '/hcaptcha/challenge': CHALLENGE, '/hcaptcha/challenge2': CHALLENGE,
              '/hcaptcha/checkbox-invisible': BADGE, '/recaptcha/api2/bframe': CHALLENGE,
              '/widget': WIDGET, '/hcaptcha/checkbox': BADGE})
try:
    import answers
    answers.set_current('https://example.test/listing', 'Selftest - CAPTCHA')

    t = T.open(url=srv.url('/parked'), wait=2.5)
    out = t.dom('--text')
    T.check('parked: every frame classified (no UNKNOWN)', 'UNKNOWN' not in out, out)
    T.check('parked: no SHOWN line', 'SHOWN:' not in out, out)
    T.check('parked: reported as not shown', 'not shown: hCaptcha' in out, out)
    T.check('parked: hidden frame text left out', 'Please try again' not in out, out)
    T.check('parked: hidden frame buttons left out', 'Verify' not in out, out)
    T.check('parked: page itself still read', 'Email' in out and 'Next' in out, out)

    t2 = T.open(url=srv.url('/shown'), wait=2.5)
    out2 = t2.dom()
    T.check('shown: every frame classified (no UNKNOWN)', 'UNKNOWN' not in out2, out2)
    T.check('shown: visible challenge reported', 'SHOWN: reCAPTCHA' in out2, out2)
    T.check('shown: parked one not reported as shown', 'SHOWN: hCaptcha' not in out2, out2)
    T.check('shown: visible frame contents listed', 'Verify [in iframe' in out2, out2)
    T.check('shown: screenshot saved', 'screenshot saved:' in out2, out2)
    shots = glob.glob(os.path.join(T.env['JOB_APPS_RECORDS'], '*', 'captcha_*.png'))
    T.check('shown: screenshot in the attempt folder', len(shots) == 1, shots)

    t3 = T.open(url=srv.url('/widget'), wait=2.5)
    out3 = t3.dom()
    T.check('widget: visible checkbox is SHOWN', 'SHOWN: hCaptcha' in out3, out3)
    T.check('widget: page Submit still listed', 'Submit |' in out3, out3)
finally:
    srv.stop()
    T.finish()
