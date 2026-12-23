#!/usr/bin/env python3
"""Self-test for pipeline.py: the database, screening, picking, the apply step and its checks, with fake models and
scripts. No network, no browser, no real records (temp folders)."""
import json
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='pipeline_test_')
for k, v in (('JOB_APPS_DATA_DIR', 'data'), ('JOB_APPS_PORTFOLIO', 'portfolio'), ('JOB_APPS_LOCK', 'lock'), ('JOB_APPS_RUN_LOGS', 'run_logs'),
             ('JOB_APPS_RECORDS', 'applications'), ('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_SCRATCH', 'scratch'),
             ('JOB_APPS_SECRETS_DIR', 'keys'), ('JOB_APPS_CACHE', 'cache')):
    os.environ[k] = os.path.join(tmp, v)
    if v != 'lock':
        os.makedirs(os.path.join(tmp, v), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import pipeline  # noqa: E402
import llm_settings  # noqa: E402
try:
    from pydantic_ai.models.test import TestModel  # noqa: E402
    HAVE_AI = True
except ImportError:
    HAVE_AI = False
import screen_queue  # noqa: E402
import reapply  # noqa: E402
import questions  # noqa: E402
import notify  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def rowd(n, company=None, country='CANADA', source='simplify', posted='2026-12-01'):
    u = 'https://jobs.test/j/%d' % n
    return dict(idx=n, country=country, company=company or 'Co%d' % n, title='SWE Intern', location='Toronto, ON', url=u, posted=posted,
                source=source, uk=u, rk='co%d|swe intern|toronto on' % n)


open(tmp + '/portfolio/resume.tex', 'w').write('\\begin{document} Test \\end{document}')
open(tmp + '/portfolio/applicant_profile.txt', 'w').write('Expected graduation (default): Apr 2028\nGraduation range: Dec 2027 to Apr 2028\n')

# --- stage 1: insert
check('insert new rows', pipeline.insert_new([rowd(1), rowd(2)]) == 2)
check('known url keys are ignored', pipeline.insert_new([rowd(1), rowd(3)]) == 1)
check('rows start as new', pipeline.status()['counts']['new'] == 3)
check('due sources: every enabled one is due at first', set(pipeline.due_sources()) == set(pipeline.sources.SOURCES))
pipeline.meta_set('collected_simplify', pipeline.now())
llm_settings.set_pipeline(poll={'discord': 5})
check('a source read just now is not due', 'simplify' not in pipeline.due_sources())

# --- stage 2: screener
recorded = []
screen_queue.record_ineligible = lambda row, reason, run_log='': recorded.append((row['uk'], reason)) and ''
verdicts = {'https://jobs.test/j/1': ('SKIP', 'CITIZEN: needs U.S. citizenship'), 'https://jobs.test/j/2': ('OK', ''), 'https://jobs.test/j/3': ('OK', '')}
screen_queue.screen_row = lambda row, grad=None: verdicts[row['uk']]
import resume_tailor  # noqa: E402
resume_tailor.posting_text = lambda url: 'Posting text for ' + url
rr = {'uk': 'https://jobs.test/j/9', 'source': 'reapply'}  # not in verdicts: any screening would raise KeyError
check('reapply rows skip all screening', pipeline.screen_listing(rr)[0] == 'queue')
if HAVE_AI:
    import agents  # noqa: E402
    reject = TestModel(call_tools=[], custom_output_args={'decision': 'reject', 'reason': 'Master only', 'grad_window': ''})
    accept = TestModel(call_tools=[], custom_output_args={'decision': 'queue', 'reason': 'fits', 'grad_window': 'after May 2028'})
    check('a fixed-rule skip is recorded without the LLM', pipeline.screener_step(model=reject) and recorded[0][0].endswith('/1'))
    check('the LLM can reject', pipeline.screener_step(model=reject) and recorded[1] == ('https://jobs.test/j/2', 'Master only'))
    check('the LLM can queue', pipeline.screener_step(model=accept))
    st = pipeline.status()
    check('states after screening', st['counts']['rejected'] == 2 and st['counts']['queued'] == 1 and st['counts']['new'] == 0, st['counts'])
    check('graduation window kept in the reason', 'after May 2028' in pipeline.get('https://jobs.test/j/3')['reason'])
    check('nothing left to screen', pipeline.screener_step(model=accept) is False)
    pipeline.insert_new([rowd(4)])
    verdicts['https://jobs.test/j/4'] = ('OK', '')
    from pydantic_ai.models.function import FunctionModel

    def down(messages, info):
        raise RuntimeError('endpoint down')
    for i in range(pipeline.SCREEN_TRIES):
        pipeline.screener_step(model=FunctionModel(down))
    r = pipeline.get('https://jobs.test/j/4')
    check('LLM failures retry, then queue unscreened', r['state'] == 'queued' and r['tries'] == pipeline.SCREEN_TRIES and 'unscreened' in r['reason'], dict(r))
else:
    print('SKIP screener tests: pydantic-ai is not installed')
    for n in (2, 3, 4):
        pipeline.insert_new([rowd(n)])
        pipeline.set_state('https://jobs.test/j/%d' % n, 'queued')

# --- stage 3: picking
for n in (5, 6, 7):
    pipeline.insert_new([rowd(n, company='Same' if n >= 6 else None, country='US' if n == 5 else 'CANADA', posted='2026-12-0%d' % (n - 4))])
    pipeline.set_state('https://jobs.test/j/%d' % n, 'queued')
q = {r['url_key']: r for r in pipeline.connect().execute("SELECT * FROM listings WHERE state='queued'")}
first = pipeline.pick_next()
check('Canada first, newest first', first and first['url_key'] in ('https://jobs.test/j/7', 'https://jobs.test/j/4', 'https://jobs.test/j/3', 'https://jobs.test/j/2'), first and first['url_key'])
pipeline.set_state(first['url_key'], 'applying', day=pipeline.today())
check('started today is counted', pipeline.started_today() == 1)
pipeline.set_state('https://jobs.test/j/6', 'applying', day=pipeline.today())
nxt = pipeline.pick_next()
check('one company per day', nxt is None or nxt['url_key'] != 'https://jobs.test/j/7', nxt and nxt['url_key'])
with open(os.path.join(tmp, 'data', 'attempted_jobs.txt'), 'w') as f:
    f.write('%s | https://jobs.test/j/5 | co5|swe intern|toronto on | APPLIED | 1 | ok\n' % pipeline.now())
pipeline.connect().execute("UPDATE listings SET state='rejected' WHERE state='queued' AND url_key != 'https://jobs.test/j/5'")
check('a listing with a record is not picked', pipeline.pick_next() is None and pipeline.get('https://jobs.test/j/5')['state'] == 'done')
reapply.add('https://jobs.test/j/5', 'co5|swe intern|toronto on', 'Co5', 'SWE Intern', 'Toronto, ON', 'CANADA')
rp = pipeline.pick_next()
check('reapply requests go first and override records', rp and rp['url_key'] == 'https://jobs.test/j/5' and rp['reapply'] == 1, rp and dict(rp))

# --- stage 3: the apply step
calls = []
tabs = ['0 | t0 | active | A | https://a', '1 | t1 | - | B | https://b', '2 | t2 | - | C | https://c']
has = {'v': 'none'}


def fake_script(name, *args, timeout=120):
    calls.append((name,) + tuple(str(a) for a in args))
    if name == 'cdp_act.py' and args[0] == 'tabs':
        return 0, '\n'.join(tabs)
    if name == 'cdp_act.py' and args[0] == 'close':
        tabs.pop(int(args[2]))
        return 0, ''
    if name == 'record.py' and args[0] == 'has':
        return 0, has['v']
    if name == 'record.py' and args[0] == 'write':
        has['v'] = '%s attempts=1 at now' % args[1]
        return 0, 'recorded'
    if name == 'diagnose.py':
        return 0, os.path.join(tmp, 'data')
    if name == 'cdp_act.py' and args[0] == 'jobright-check':
        return jobright['check'], 'NO_APPLY_BUTTON' if jobright['check'] == 3 else 'APPLY_BUTTON'
    return 0, ''


jobright = {'check': 0}


pipeline.run_script = fake_script
pipeline.start_browser = lambda: (True, '')
check('tabs are closed down to one blank tab', pipeline.close_tabs() == 1 and ('cdp_act.py', 'goto', 'about:blank', '--tab', '0') in calls and len(tabs) == 1)

if HAVE_AI:
    pings = []
    notify.question_ping = lambda qq: pings.append(qq)
    notify.blocker_ping = lambda t: pings.append(t)
    row = pipeline.get('https://jobs.test/j/5')
    applied = TestModel(call_tools=[], custom_output_args={'status': 'APPLIED', 'reason': 'confirmation page', 'fields_fixed': ['phone']})
    st, err = pipeline.apply_listing(row, applied)
    writes = [c for c in calls if c[0] == 'record.py' and c[1] == 'write']
    check('the applicant result is recorded when it did not record itself', st == 'APPLIED' and not err and writes and writes[0][2] == 'APPLIED'
          and '--run-log' in writes[0] and '--company' in writes[0], (st, err, writes))
    check('listing is done with its status', pipeline.get('https://jobs.test/j/5')['state'] == 'done' and pipeline.get('https://jobs.test/j/5')['status'] == 'APPLIED')
    check('today has a run log', os.path.exists(pipeline.run_log_path()))
    import attempt
    import agent_log
    check('the service lines are kept in pipeline.log', any('applied-step Co5' in l for l in agent_log.pipeline_tail(20)))
    check('code started the listing: its attempt folder exists for the listing', pipeline.newest_attempt('https://jobs.test/j/5') is not None)
    pipeline.set_state('https://jobs.test/j/5', 'queued')
    pipeline.apply_listing(pipeline.get('https://jobs.test/j/5'), applied)
    logs = pipeline.newest_attempt('https://jobs.test/j/5').get('agent_logs') or []
    check('the attempt points to the applicant\'s run log (the helpers are in it)', [x.split('/')[0] for x in logs] == ['applicant']
          and all(os.path.exists(agent_log.log_path(*x.split('/'))) for x in logs), logs)

    calls.clear()
    has['v'] = 'none'
    pipeline.set_state('https://jobs.test/j/2', 'queued')
    blocked = TestModel(call_tools=[], custom_output_args={'status': 'BLOCKED', 'reason': 'needs a fact', 'missing_fields': ['Hours per week']})
    st, err = pipeline.apply_listing(pipeline.get('https://jobs.test/j/2'), blocked)
    check('BLOCKED with missing fields asks the owner', st == 'BLOCKED' and len(pings) == 1 and pings[0]['field'] == 'Hours per week'
          and len(questions.open_questions()) == 1, pings)

    # Jobright: the check before the applicant, the mark after an APPLIED
    jr = 'https://jobright.ai/jobs/info/' + 'a' * 24
    pipeline.insert_new([dict(rowd(70, company='Jr Co'), url=jr, uk=jr)])
    pipeline.set_state(jr, 'queued')
    calls.clear()
    has['v'] = 'none'
    jobright['check'] = 3
    st, err = pipeline.apply_listing(pipeline.get(jr), FunctionModel(lambda m, i: (_ for _ in ()).throw(RuntimeError('the applicant must not run'))))
    w = [c for c in calls if c[:2] == ('record.py', 'write')]
    check('a Jobright listing Jobright already counts as applied is recorded APPLIED without an applicant run',
          st == 'APPLIED' and w and w[0][2] == 'APPLIED' and 'already applied on Jobright' in w[0] and pipeline.get(jr)['status'] == 'APPLIED', (st, err, w))
    jobright['check'] = 0
    calls.clear()
    has['v'] = 'none'
    pipeline.set_state(jr, 'queued')
    st, err = pipeline.apply_listing(pipeline.get(jr), applied)
    check('after an APPLIED on a Jobright listing, code marks it applied on Jobright', st == 'APPLIED' and ('cdp_act.py', 'jobright-applied') in calls, calls)
    pipeline.set_state(jr, 'rejected')

    calls.clear()
    has['v'] = 'none'
    pipeline.set_state('https://jobs.test/j/3', 'queued')

    def crash(messages, info):
        raise RuntimeError('boom')
    st, err = pipeline.apply_listing(pipeline.get('https://jobs.test/j/3'), FunctionModel(crash))
    w = [c for c in calls if c[0] == 'record.py' and c[1] == 'write']
    check('a crash is recorded FAILED with debug evidence', st == 'FAILED' and w and '--debug-dir' in w[0] and any(c[0] == 'diagnose.py' for c in calls), (st, calls))

    calls.clear()
    has['v'] = 'FAILED attempts=1 at 2026-12-19'  # an earlier try of the listing failed too
    pipeline.set_state('https://jobs.test/j/3', 'queued')
    failed = TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'sign-in rejected', 'cause': 'site'})
    st, err = pipeline.apply_listing(pipeline.get('https://jobs.test/j/3'), failed)
    w = [c for c in calls if c[0] == 'record.py' and c[1] == 'write']
    check('a requeued listing that fails again is recorded again (an earlier record with the same status does not stop it)',
          st == 'FAILED' and w and w[0][2] == 'FAILED' and 'sign-in rejected' in w[0], (st, w))

    calls.clear()
    has['v'] = 'none'
    pipeline.set_state('https://jobs.test/j/4', 'queued')
    from pydantic_ai.exceptions import ModelHTTPError

    def auth(messages, info):
        raise ModelHTTPError(401, 'claude', {'error': 'bad key'})
    st, err = pipeline.apply_listing(pipeline.get('https://jobs.test/j/4'), FunctionModel(auth))
    r = pipeline.get('https://jobs.test/j/4')
    check('a setup error requeues the listing and writes no record', st == '' and err and r['state'] == 'queued' and not [c for c in calls if c[1:2] == ('write',)], (st, err, dict(r)))
else:
    print('SKIP apply tests: pydantic-ai is not installed')

# --- retries: a FAILED a stronger model could fix is queued once more
if HAVE_AI:
    import attempt  # noqa: E402
    import sqlite3  # noqa: E402
    from pydantic_ai.messages import ModelResponse, ToolCallPart  # noqa: E402
    reapply.cancel('https://jobs.test/j/5')
    pipeline.connect().execute("UPDATE listings SET state='done' WHERE state IN ('queued','applying','tailoring')")
    UK = lambda n: 'https://jobs.test/j/%d' % n  # noqa: E731
    record_file = os.path.join(tmp, 'data', 'attempted_jobs.txt')

    def listing(n):
        pipeline.insert_new([rowd(n, company='Retry%d' % n)])
        pipeline.set_state(UK(n), 'queued')

    START = {'v': '2026-12-13T10:00:00Z', 'meta': {}}

    def fake_begin(url, name, run_log='', country='', location=''):
        """attempt.begin_listing with a fixed start time, so the test knows each attempt's id."""
        aid = attempt.make_id(url, START['v'])
        attempt.save(attempt.new_meta(aid, url_key=attempt.ukey(url), started=START['v'], **START['meta']))
        return aid
    attempt.begin_listing = fake_begin

    def first_try(n, a1=None, **out):
        """Run the first try of a fresh listing (its attempt a1 is made by begin); `out` is the model's answer (none: the
        agent crashes)."""
        listing(n)
        START['v'], START['meta'] = '2026-12-13T10:00:00Z', ({'reason': 'the school field would not fill', 'step': 'page 2'} if a1 else {})
        calls.clear()
        has['v'] = 'none'
        model = TestModel(call_tools=[], custom_output_args=out) if out else FunctionModel(crash)
        pipeline.apply_listing(pipeline.get(UK(n)), model)
        return pipeline.get(UK(n))

    check('no retry model: a crash is simply FAILED', first_try(30)['state'] == 'done')
    llm_settings.set_retry(model='big', effort='high')
    a1 = attempt.make_id(UK(31), '2026-12-13T10:00:00Z')
    r = first_try(31, a1)
    check('a crash is queued for a retry', r['state'] == 'queued' and r['retry'] == 1 and r['retried'] == 1 and r['status'] == ''
          and r['reason'].startswith('retry with big: RuntimeError: boom') and r['attempt'] == a1, dict(r))
    check('the first try is stamped try 1 with its model', attempt.load(a1)['try'] == 1 and attempt.load(a1)['model'])
    r = first_try(32, status='FAILED', reason='could not fill the school field', cause='agent')
    check('FAILED caused by the agent is retried', r['state'] == 'queued' and r['retry'] == 1 and 'could not fill' in r['reason'], dict(r))
    check('FAILED caused by the site is not retried', first_try(33, status='FAILED', reason='captcha', cause='site')['state'] == 'done')
    check('FAILED with no cause is not retried', first_try(34, status='FAILED', reason='odd')['state'] == 'done')
    for n, st in ((35, 'UNCONFIRMED'), (36, 'BLOCKED'), (37, 'INELIGIBLE'), (38, 'APPLIED')):
        check('%s is not retried' % st, first_try(n, status=st, reason='x', cause='agent')['state'] == 'done')
    llm_settings.set_retry(all=True)
    check('retry_all retries a FAILED caused by the site', first_try(39, status='FAILED', reason='captcha', cause='site')['retry'] == 1)
    check('retry_all still never retries UNCONFIRMED, BLOCKED or INELIGIBLE',
          all(first_try(n, status=st, reason='x', cause='agent')['state'] == 'done' for n, st in ((40, 'UNCONFIRMED'), (41, 'BLOCKED'), (42, 'INELIGIBLE'))))
    llm_settings.set_retry(all=False)
    # the pending retries are 31, 32 and 39; each has its first try's FAILED record
    with open(record_file, 'a') as f:
        for n in (31, 32, 39):
            f.write('%s | %s | co%d|swe intern|toronto on | FAILED | 1 | first try\n' % (pipeline.now(), UK(n), n))
        f.write('%s | %s | co32|swe intern|toronto on | UNCONFIRMED | 1 | may have gone through\n' % (pipeline.now(), UK(32)))
    pipeline.connect().execute("UPDATE listings SET posted='2026-12-20' WHERE url_key=?", (UK(32),))  # sorts first
    pipeline.connect().execute("UPDATE listings SET posted='2026-12-10' WHERE url_key=?", (UK(31),))
    got = pipeline.pick_next()
    check('a pending retry is picked although its first try left a FAILED record, and its company already ran today',
          got and got['retry'] == 1 and got['url_key'] == UK(31), got and dict(got))
    check('an UNCONFIRMED record stops a pending retry', pipeline.get(UK(32))['state'] == 'done' and pipeline.get(UK(32))['status'] == 'SKIPPED')
    listing(50)
    check('pending retries come before ordinary listings', pipeline.pick_next()['retry'] == 1)
    pipeline.set_state(UK(50), 'rejected')

    # the retry itself
    uk = got['url_key']
    a2 = attempt.make_id(uk, '2026-12-13T10:30:00Z')
    START['v'], START['meta'] = '2026-12-13T10:30:00Z', {}  # the retry's own attempt, made by begin
    seen, variants = [], []

    def spy(messages, info):
        seen.append(str(messages))
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'status': 'APPLIED', 'reason': 'confirmation page'})])

    agents.llm.model_for = lambda role, variant='': (variants.append((role, variant)), (FunctionModel(spy), {}))[1]
    has['v'] = 'FAILED attempts=1'
    st, err = pipeline.apply_listing(pipeline.get(uk))
    r = pipeline.get(uk)
    check('the retry uses the retry model', st == 'APPLIED' and variants == [('applicant', 'retry')], (st, variants))
    check('the retry task says it is a second try, why, and to sign in', 'SECOND TRY' in seen[0] and 'the school field would not fill' in seen[0]
          and 'page 2' in seen[0] and 'sign in' in seen[0], seen[0][:300])
    check('after the retry the listing is done and nothing is pending', r['state'] == 'done' and r['status'] == 'APPLIED' and r['retry'] == 0
          and r['retried'] == 1 and r['attempt'] == a2, dict(r))
    m1, m2 = attempt.load(a1), attempt.load(a2)
    check('attempt meta: model, try and the links between the two tries', m1['try'] == 1 and m1['next_attempt'] == a2 and 'previous_attempt' not in m1
          and m2['try'] == 2 and m2['previous_attempt'] == a1 and m2['model'] == 'big' and m1['model'] != 'big'
          and [x.split('/')[0] for x in m2['agent_logs']] == ['applicant'], (m1, m2))
    check('a listing is never retried twice', not pipeline.retry_wanted(r, agents.Result(output=None, error='x')))

    other = UK(39)
    has['v'] = 'FAILED attempts=1'
    agents.llm.model_for = lambda role, variant='': (FunctionModel(crash), {})
    START['v'] = '2026-12-13T11:00:00Z'
    st, err = pipeline.apply_listing(pipeline.get(other))
    r = pipeline.get(other)
    check('a retry that fails is done FAILED, not queued again', st == 'FAILED' and r['state'] == 'done' and r['retry'] == 0, dict(r))

    def auth_down(messages, info):
        raise ModelHTTPError(401, 'claude', {'error': 'bad key'})
    pipeline.insert_new([rowd(60)])
    pipeline.set_state(UK(60), 'queued', retry=1, retried=1)
    agents.llm.model_for = lambda role, variant='': (FunctionModel(auth_down), {})
    st, err = pipeline.apply_listing(pipeline.get(UK(60)))
    check('a setup error on a retry keeps it pending', st == '' and err and pipeline.get(UK(60))['state'] == 'queued' and pipeline.get(UK(60))['retry'] == 1)
    pipeline.set_state(UK(60), 'rejected')

    # an owner reapply is a fresh start, not a retry
    pipeline.set_state(UK(32), 'queued', retry=1, retried=1)
    reapply.add(UK(32), 'co32|swe intern|toronto on', 'Co32', 'SWE Intern', 'Toronto, ON', 'CANADA')
    pipeline.sync_reapply()
    r = pipeline.get(UK(32))
    check('an owner reapply clears a pending retry', r['reapply'] == 1 and r['retry'] == 0 and r['retried'] == 0, dict(r))
    reapply.cancel(UK(32))
    pipeline.set_state(UK(32), 'rejected')

    # a database from before the retry feature
    real_db = pipeline.DB
    pipeline.DB = os.path.join(tmp, 'old.db')
    old = sqlite3.connect(pipeline.DB)
    old.execute("CREATE TABLE listings (url_key TEXT PRIMARY KEY, company TEXT, state TEXT NOT NULL DEFAULT 'new', reapply INTEGER DEFAULT 0)")
    old.execute("INSERT INTO listings(url_key, company, state) VALUES('u', 'Old Co', 'queued')")
    old.commit()
    old.close()
    c = pipeline.connect()
    cols = {x['name'] for x in c.execute('PRAGMA table_info(listings)')}
    row = c.execute("SELECT * FROM listings WHERE url_key='u'").fetchone()
    check('an old database gets the retry columns and keeps its rows', {'retry', 'retried'} <= cols and row['company'] == 'Old Co' and row['retry'] == 0)
    pipeline.connect()  # a second connect must not fail
    pipeline.DB = real_db
    check('status shows the retry flag and model', all('retry' in x for x in pipeline.status()['listings']) and pipeline.status()['retry_model'] == 'big')
    del agents.llm.model_for

pipeline.set_state('https://jobs.test/j/6', 'applying')
pipeline.recover()
check('recover: a listing with no record goes back to the queue', pipeline.get('https://jobs.test/j/6')['state'] in ('queued', 'done'))
check('setup errors are blockers', pipeline.is_blocker('ModelAuthenticationError: x') and not pipeline.is_blocker('RuntimeError: x'))
s = pipeline.status()
check('status document', set(s) >= {'paused', 'counts', 'listings', 'collected', 'started_today', 'open_questions'} and json.dumps(s))
fds = len(os.listdir('/proc/self/fd'))
for _ in range(50):
    pipeline.meta_get('nothing')
check('`with connect()` closes its connection (no fd leak)', len(os.listdir('/proc/self/fd')) <= fds + 2)
llm_settings.set_pipeline(paused=True)
check('pause flag in status', pipeline.status()['paused'] is True)
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
