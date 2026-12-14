#!/usr/bin/env python3
"""Self-test for questions.py: ask, dedupe, answer (profile and reapply). Temp folders only."""
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='questions_test_')
for k, v in (('JOB_APPS_DATA_DIR', 'data'), ('JOB_APPS_PORTFOLIO', 'portfolio'), ('JOB_APPS_LOCK', 'lock'), ('JOB_APPS_RUN_LOGS', 'run_logs'),
             ('JOB_APPS_RECORDS', 'applications'), ('JOB_APPS_ANSWERS', 'answers')):
    os.environ[k] = os.path.join(tmp, v)
os.makedirs(tmp + '/portfolio')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import questions  # noqa: E402
import reapply  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


row = dict(company='Acme', title='SWE Intern', location='Toronto, ON', country='CANADA', url='https://jobs.test/a/1', uk='https://jobs.test/a/1',
           rk='acme|swe intern|toronto on')
open(tmp + '/portfolio/applicant_profile.txt', 'w').write('Name: Test\nExpected graduation (default): Apr 2028')
q = questions.ask('att1', row, 'Hours per week')
check('ask saves the question', q['field'] == 'Hours per week' and 'Hours per week' in q['question'] and q['attempt'] == 'att1', q)
check('asking again returns the same open question', questions.ask('att2', row, 'hours per week ')['id'] == q['id'] and len(questions.open_questions()) == 1)
check('another field is another question', questions.ask('att1', row, 'Preferred pronouns')['id'] != q['id'] and len(questions.open_questions()) == 2)
try:
    questions.answer(q['id'], '  ')
    check('empty answer refused', False)
except questions.Err:
    check('empty answer refused', True)
try:
    questions.answer('nope', 'x')
    check('unknown question refused', False)
except questions.Err:
    check('unknown question refused', True)
a = questions.answer(q['id'], 'Up to 40,\nflexible')
prof = open(tmp + '/portfolio/applicant_profile.txt').read()
check('answer goes into the profile as Q/A', 'Q: The application asks for "Hours per week"' in prof and 'A: Up to 40, flexible' in prof, prof)
check('profile header added once', prof.count(questions.HEADER) == 1)
check('original profile text kept', prof.startswith('Name: Test\nExpected graduation (default): Apr 2028'))
check('the question is closed', [x['field'] for x in questions.open_questions()] == ['Preferred pronouns'] and
      any(x['answer'] == 'Up to 40,\nflexible' for x in questions.all_questions()))
p = reapply.pending()
check('the listing is queued again', 'https://jobs.test/a/1' in p and p['https://jobs.test/a/1']['company'] == 'Acme' and a['company'] == 'Acme', p)
questions.answer(questions.open_questions()[0]['id'], 'they/them')
prof = open(tmp + '/portfolio/applicant_profile.txt').read()
check('a second answer is appended under the same header', prof.count(questions.HEADER) == 1 and prof.rstrip().endswith('A: they/them'))
check('nothing is open', questions.open_questions() == [])
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
