#!/usr/bin/env python3
import datetime, importlib.util, os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
spec = importlib.util.spec_from_file_location('dp', config.script('discord_parse.py'))
dp = importlib.util.module_from_spec(spec); spec.loader.exec_module(dp)
now = datetime.datetime.now(datetime.timezone.utc)
def sid(h): return str((int((now - datetime.timedelta(hours=h)).timestamp() * 1000) - 1420070400000) << 22)
cases = [
 ({'id': sid(1), 'content': '**Shopify** - Software Engineer Intern (Summer 2027)\nLocation: Toronto, ON\nhttps://boards.greenhouse.io/shopify/jobs/1'}, ('Shopify', 'intern', 'Toronto, ON')),
 ({'id': sid(2), 'content': '', 'embeds': [{'title': 'Backend Developer, New Grad at Stripe', 'url': 'https://stripe.com/jobs/2'}]}, ('Stripe', 'newgrad', '')),
 ({'id': sid(3), 'content': 'Data Analyst Intern https://x.com/a'}, None),
 ({'id': sid(3), 'content': 'Software Engineer Intern, no link'}, None),
 ({'id': sid(3), 'content': 'Senior Software Engineer https://example.com/j'}, None),
 ({'id': sid(3), 'content': 'Software Engineering Intern https://acme.wd1.myworkdayjobs.com/en/job/1 join us https://discord.gg/abc'}, ('acme', 'intern', '')),
]
bad = 0
for i, (m, exp) in enumerate(cases):
    r = dp.parse_message(m, now)
    got = None if r is None else (r['company'], r['kind'], r['location'])
    ok = got == exp
    bad += not ok
    print('PASS' if ok else 'FAIL', i, got, 'expected', exp)
print('%d of %d passed' % (len(cases) - bad, len(cases)))
raise SystemExit(bad)
