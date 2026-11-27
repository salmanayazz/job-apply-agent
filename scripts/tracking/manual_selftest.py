#!/usr/bin/env python3
"""Self-test for manual.py (applied by hand) and its effect on screen_queue.py. Temp folders only, no network
(the HTTP fetch is replaced by canned pages)."""
import json
import os
import subprocess
import sys
import tempfile

tmp = tempfile.mkdtemp(prefix='manual_test_')
for k, v in (('JOB_APPS_DATA_DIR', 'data'), ('JOB_APPS_LOCK', 'lock'), ('JOB_APPS_EVENTS', 'events.jsonl'),
             ('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_LISTING', 'current_listing.json'),
             ('JOB_APPS_RECORDS', 'applications'), ('JOB_APPS_RUN_LOGS', 'run_logs')):
    os.environ[k] = os.path.join(tmp, v)
os.makedirs(os.path.join(tmp, 'data'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import manual  # noqa: E402
import attempt  # noqa: E402
import reapply  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)[:400]))


LD = {'@context': 'https://schema.org', '@graph': [{'@type': 'Organization', 'name': 'x'}, {
    '@type': 'JobPosting', 'title': 'Robotics Software Intern', 'hiringOrganization': {'@type': 'Organization', 'name': 'Acme Robotics'},
    'jobLocation': [{'@type': 'Place', 'address': {'addressLocality': 'Waterloo', 'addressRegion': 'Ontario', 'addressCountry': 'CA'}}],
    'description': '<p>Build robots.</p><script>evil()</script><ul><li>C++</li></ul>', 'datePosted': '2026-11-20',
    'baseSalary': {'currency': 'CAD', 'value': {'minValue': 25, 'maxValue': 30, 'unitText': 'HOUR'}}}]}
PAGES = {
    'https://boards.example.com/acme/1': '<html><head><title>Acme</title><script type="application/ld+json">%s</script>'
                                        '</head><body>shell</body></html>' % json.dumps(LD).replace('</', '<\\/'),  # as pages escape it
    'https://plain.example.com/job': '<html><head><title>Intern | Plain Co</title><script>x()</script></head>'
                                     '<body><h1>Intern</h1><p>Do things.</p></body></html>',
}
manual._resolve = lambda url: ('h', 443, None)  # no DNS in the test


def fake_get(url, accept='', timeout=30):
    if url not in PAGES:
        raise manual.Err('could not fetch %s: HTTP 404' % url)
    return url, PAGES[url]


manual.get = fake_get

d = manual.fetch_details('https://boards.example.com/acme/1')
check('JobPosting data read from @graph', (d['company'], d['role'], d['location']) == ('Acme Robotics', 'Robotics Software Intern',
                                                                                     'Waterloo, ON'), d)
check('description kept, scripts dropped', 'Build robots.' in d['text'] and 'C++' in d['text'] and 'evil' not in d['html'], d['text'])
check('salary and date in the facts', d['facts'].get('Salary') == 'CAD 25-30 per hour' and d['facts'].get('Posted') == '2026-11-20',
      d['facts'])
d = manual.fetch_details('https://plain.example.com/job')
check('a page without JobPosting data is kept whole, without scripts', d['source'] == 'the page itself' and 'Do things.' in d['text']
      and 'x()' not in d['html'] and '<base href="https://plain.example.com/job"' in d['html'] and d['title'] == 'Intern | Plain Co', d)
check('the Workday URL pattern', bool(manual.WORKDAY.match('https://zoll.wd5.myworkdayjobs.com/en-US/zollmedicalcorp/job/Chelmsford-MA/'
                                                           'Software-Automation-Intern_R20929/apply/applyManually'))
      and manual.WORKDAY.match('https://acme.wd1.myworkdayjobs.com/Careers/job/X/Y_R1').group(3) == 'Careers')
real_resolve = manual.__dict__.get('_resolve')
import importlib  # noqa: E402
fresh = importlib.reload(manual)  # the real address check
for u in ('http://127.0.0.1:8765/', 'http://10.0.0.1/', 'file:///etc/passwd', 'ftp://example.com/'):
    try:
        fresh._resolve(u)
        check('refused: ' + u, False)
    except fresh.Err:
        check('refused: ' + u, True)
manual = fresh
manual._resolve = lambda url: ('h', 443, None)
manual.get = fake_get

# add from a URL: records, folder, posting
m = manual.add('https://boards.example.com/acme/1', note='applied on their site')
att = open(os.path.join(tmp, 'data', 'attempted_jobs.txt')).read()
app = open(os.path.join(tmp, 'data', 'applied_jobs.txt')).read()
RK = 'acme robotics|robotics software intern|waterloo on'
check('attempted_jobs.txt has an APPLIED line with the role key', '| https://boards.example.com/acme/1 | %s | APPLIED | 1 | ' % RK in att, att)
check('applied_jobs.txt has the line', app.count('https://boards.example.com/acme/1') == 2 and RK in app, app)
check('attempt folder: manual, APPLIED, audited, posting saved', m['manual'] and m['status'] == 'APPLIED' and m['run'] == 'manual'
      and m['audited'] and m['notes'] == 'applied on their site'
      and 'Build robots.' in open(os.path.join(attempt.folder(m['id']), 'posting.txt')).read(), m)
check('no metrics event (the bot did not apply)', not os.path.exists(os.path.join(tmp, 'events.jsonl')))
m2 = manual.add('https://boards.example.com/acme/1')
check('a second add does not duplicate applied_jobs.txt', open(os.path.join(tmp, 'data', 'applied_jobs.txt')).read().count('\n') == 1)

# company and role are required when the page does not give them
try:
    manual.add('https://plain.example.com/job')
    check('company and role required', False)
except manual.Err as e:
    check('company and role required', 'company and role' in str(e), e)
m = manual.add('https://gone.example.com/job', company='Gone Co', role='Intern', location='Austin, TX')
check('a failed fetch still records it, with the error kept', m['fetch_error'] and m['role_key'] == 'gone co|intern|austin tx'
      and not os.path.exists(os.path.join(attempt.folder(m['id']), 'posting.html')), m)

# from an attempt: its keys and its saved posting; a pending reapply is used up
J = 'https://jobright.ai/jobs/info/' + 'd' * 24
src = attempt.make_id(J, '2026-11-21T10:00:00Z')
attempt.save(attempt.new_meta(src, run='2026-11-21T10-00-00Z', company='Delta', role='SWE Intern', location='toronto on',
                              listing_url=J, url_key=J, role_key='delta|swe intern|toronto on', status='BLOCKED',
                              reason='CAPTCHA on the employer form', started='2026-11-21T10:00:00Z'))
attempt.store_posting(src, '<html><body><p>Delta job text</p></body></html>', 'https://delta.example.com/1')
reapply.add(J, 'delta|swe intern|toronto on', 'Delta', 'SWE Intern', 'toronto on')
m = manual.add(from_attempt=src)
check('from an attempt: same keys, posting copied, no fetch', m['url_key'] == J and m['role_key'] == 'delta|swe intern|toronto on'
      and m['from_attempt'] == src and 'Delta job text' in open(os.path.join(attempt.folder(m['id']), 'posting.txt')).read(), m)
check('the pending reapply request is used up', not reapply.pending())

# screen_queue: skipped by URL key and by role key under another URL
Q = os.path.join(tmp, 'queue.tsv')
other = 'https://jobright.ai/jobs/info/' + 'e' * 24
rows = [(1, 'CANADA', 'Delta', 'SWE Intern', 'Toronto, ON', J, 'delta|swe intern|toronto on'),
        (2, 'CANADA', 'Acme Robotics', 'Robotics Software Intern', 'Waterloo, ON', other, RK),
        (3, 'US', 'Fresh Co', 'Intern', 'Austin, TX', 'https://jobright.ai/jobs/info/' + 'f' * 24, 'fresh co|intern|austin tx')]
with open(Q, 'w') as f:
    for r in rows:
        f.write('%d\t%s\t%s\t%s\t%s\t%s\t2026-11-21T01:00Z\tjobright\t%s\t%s\n' % (r[0], r[1], r[2], r[3], r[4], r[5], r[5], r[6]))
p = subprocess.run([sys.executable, config.script('screen_queue.py'), 'remaining', '--queue', Q, '--since', '2000-01-01T00:00:00Z'],
                   capture_output=True, text=True, env=os.environ)
out = p.stdout + p.stderr
check('queue skips the listing applied by hand (URL key)', 'Delta' not in out, out)
check('queue skips the same job under another URL (role key)', 'Acme Robotics' not in out, out)
check('other listings stay', 'Fresh Co' in out and 'remaining=1' in out, out)

print('\nSUMMARY: %d passed, %d failed' % (sum(res), len(res) - sum(res)))
sys.exit(0 if all(res) else 1)
