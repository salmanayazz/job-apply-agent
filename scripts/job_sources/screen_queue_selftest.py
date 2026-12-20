#!/usr/bin/env python3
"""Self-test for screen_queue.py: the rules, the page-facts cache, no-data and bot-check pages, records.
No network (fetch and curl are faked), temp folders only."""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/

tmp = tempfile.mkdtemp(prefix='screen_queue_test_')
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
os.makedirs(tmp + '/data')
import config  # noqa: E402,F401
import screen_queue as sq  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


@contextlib.contextmanager
def patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


def page_html(jr, company='Acme Corp', extra=''):
    data = {'props': {'pageProps': {'dataSource': {'jobResult': jr, 'companyResult': {'companyName': company}}}}}
    return '<html><script id="__NEXT_DATA__" type="application/json">%s</script>%s</html>' % (json.dumps(data), extra)


def cache_pages():
    with open(sq.CACHE, encoding='utf-8') as f:
        return json.load(f)['pages']


IDS = ['a' * 24, 'b' * 24, 'c' * 24, 'd' * 24, 'e' * 24]
PAGES = {  # job id -> jobResult ({} = page with no data)
    IDS[0]: {'jobTitle': 'SWE Intern', 'isDeleted': True, 'qualifications': {'mustHave': ['x']}},
    IDS[1]: {'jobTitle': 'SWE Intern', 'qualifications': {'mustHave': ['Must graduate between Dec 2027 and May 2028.', 'Python.']}},
    IDS[2]: {},
    IDS[3]: {'jobTitle': 'SWE Intern', 'qualifications': {'mustHave': ['Python.']}},
    IDS[4]: {'jobTitle': 'SWE Intern', 'internGraduateDate': 'Graduate by Fall 2027', 'qualifications': {'mustHave': ['Python.']}},
}
fetches = []


def fake_fetch(url):
    jid = sq.job_id(url)
    if not jid:
        return None, None
    fetches.append(jid)
    return PAGES[jid], page_html(PAGES[jid])


real_fetch = sq.fetch_jobright
sq.fetch_jobright = fake_fetch
sq.resume_grad = lambda: (2027, 12)
sq.reapply.pending = lambda: {}


def mkrow(i, source='jobright-ca', country='CANADA', url=None):
    u = url or 'https://jobright.ai/jobs/info/' + IDS[i]
    return dict(country=country, company='Co%d' % (i + 1), title='SWE Intern', location='Toronto', url=u,
                posted='2026-12-18T00:00Z', source=source, uk=u, rk='co%d|swe intern|toronto' % (i + 1))


try:
    fetches.clear()
    v0, v1 = sq.screen_row(mkrow(0)), sq.screen_row(mkrow(1))
    check('a closed page is a SKIP, an open one OK', v0[0] == 'SKIP' and v0[1].startswith('CLOSED') and v1[0] == 'OK', (v0, v1))
    fetches.clear()
    sq.screen_row(mkrow(1))
    check('a page read once is cached: no second fetch', not fetches, fetches)
    check('no temp file is left behind', not [f for f in os.listdir(tmp + '/data') if f.endswith('.tmp')])
    pages = cache_pages()
    e = pages[IDS[1]]
    check('the written cache is valid JSON holding page facts, not verdicts',
          e['facts']['jobTitle'] == 'SWE Intern' and e['closed'] is False and e['company'] == 'Acme Corp' and 'verdict' not in e
          and 'key' not in e and pages[IDS[0]]['facts']['isDeleted'] is True, e)

    # a rule change applies to cached facts at once (no fetch, no country/grad key)
    fetches.clear()
    r = mkrow(4)
    v1 = sq.screen_row(r, (2027, 12))
    n_fetch = len(fetches)
    v2 = sq.screen_row(r, (2028, 5))
    check('a different graduation date re-judges the cached page without fetching',
          v1[0] == 'OK' and v2[0] == 'SKIP' and v2[1].startswith('GRAD_DATE') and len(fetches) == n_fetch == 1, (v1, v2, fetches))
    check('country change re-judges cached facts too', sq.screen_row(mkrow(0, country='US'), (2027, 12))[0] == 'SKIP')

    # screen_row is exactly decide()'s pair
    same = all(sq.screen_row(mkrow(i), (2027, 12)) == sq.decide(mkrow(i), PAGES[IDS[i]], (2027, 12)) for i in (0, 1, 3, 4))
    d = mkrow(9, source='simplify', country='US', url='https://ex.com/j/1')
    check('screen_row returns decide()\'s pair', same and sq.screen_row(d, (2027, 12)) == sq.decide(d, None, (2027, 12)))
    check('a non-Jobright row is not screened', sq.screen_row(d)[0] == 'UNSCREENED')

    # reapply rows are never fetched
    fetches.clear()
    v = sq.screen_row(mkrow(3, source='reapply'))
    check('a Jobright reapply row is never screened or fetched', v == ('OK', 'reapply requested by the owner') and not fetches, (v, fetches))

    # no-data page: not cached, fetched again later
    fetches.clear()
    v = sq.screen_row(mkrow(2))
    check('a no-data page is UNSCREENED', v[0] == 'UNSCREENED', v)
    check('a no-data page is not cached', IDS[2] not in cache_pages())
    sq.screen_row(mkrow(2))
    check('a no-data page is fetched again on a later call', fetches.count(IDS[2]) == 2, fetches)

    # the cache is best effort
    for bad in ('[1, 2]', '{"pages": [1]}', '{"pages": {"%s": "junk", "%s": {"facts": 3, "ts": 1}}}' % (IDS[3], IDS[1]), 'not json {'):
        open(sq.CACHE, 'w').write(bad)
        fetches.clear()
        v = sq.screen_row(mkrow(3), (2027, 12))
        v_b = sq.screen_row(mkrow(1), (2027, 12))
        pg = cache_pages()
        check('a bad cache (%s...) is treated as empty and rewritten' % bad[:12],
              v[0] == 'OK' and v_b[0] == 'OK' and IDS[3] in fetches and IDS[1] in fetches and isinstance(pg, dict) and pg[IDS[3]]['facts'], (v, fetches, pg))
    blocker = tmp + '/afile'
    open(blocker, 'w').write('x')
    with patched(sq, CACHE=blocker + '/cache.json'):
        try:
            ok = sq.screen_row(mkrow(1))[0] == 'OK'
            sq.cache_update({'z': {'ts': time.time(), 'facts': {'a': 1}}})
        except Exception as ex:  # noqa: BLE001
            ok = False
            print(ex)
    check('a failed cache write does not raise', ok)

    # cache_update from several threads keeps every key
    open(sq.CACHE, 'w').write('{}')
    ts = [threading.Thread(target=sq.cache_update, args=({'t%02d' % i: dict(ts=time.time(), facts={'k': i})},)) for i in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check('threads calling cache_update keep every key', set('t%02d' % i for i in range(16)) <= set(cache_pages()), sorted(cache_pages()))
    sq.cache_update({'old': dict(ts=time.time() - 15 * 86400, facts={'k': 1})})
    check('entries older than 14 days are dropped on write', 'old' not in cache_pages())
    c1 = sq.cache_load()
    check('the parsed cache is reused until the file changes', sq.cache_load() is c1)

    # the real fetch with fake curl/time
    calls = []
    htmls = {}

    def fake_run(cmd, **k):
        calls.append(cmd[-1][-24:])
        return types.SimpleNamespace(stdout=htmls.get(cmd[-1][-24:], '<html></html>'), returncode=0)

    fake_time = types.SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=lambda s: None)
    real_gap = sq.JR_GAP
    sq.JR_GAP = 0
    X, Y = 'f' * 24, '1' * 24
    ux = 'https://jobright.ai/jobs/info/' + X
    PAGES_OK = {'jobTitle': 'SWE Intern', 'qualifications': {'mustHave': ['Python.']}}
    htmls[Y] = page_html(PAGES_OK, 'Beta Inc', 'This job has closed')
    with patched(sq, subprocess=types.SimpleNamespace(run=fake_run), time=fake_time, fetch_jobright=real_fetch):
        r1 = real_fetch(ux)
        n1 = len(calls)
        check('an empty page returns {} after the back-off tries', r1[0] == {} and n1 == 3, (r1, n1))
        # a page that loads: closed flag and company come from the HTML and are cached
        v = sq.screen_row(mkrow(1, url='https://jobright.ai/jobs/info/' + Y), (2027, 12))
        ent = cache_pages()[Y]
        check('a loaded page caches the closed flag from the HTML and the company',
              v[0] == 'SKIP' and v[1].startswith('CLOSED') and ent['closed'] is True and ent['company'] == 'Beta Inc', (v, ent))
        # a bot-check page: no back-off, nothing cached as facts, later fetches also make a single attempt
        BOT = '<html><head><title>Security check | Jobright</title></head><body>checking</body></html>'
        sleeps = []
        fake_time.sleep = lambda x: sleeps.append(x) if x else None  # the 0 s gap sleeps do not count
        Z1, Z2 = '2' * 24, '3' * 24
        htmls[Z1] = htmls[Z2] = BOT
        n0 = len(calls)
        sq._jr_blocked[0] = None
        rz = real_fetch('https://jobright.ai/jobs/info/' + Z1)
        check('a bot-check page: one attempt, no back-off, empty result', rz[0] == {} and len(calls) == n0 + 1 and not sleeps, (rz[0], len(calls) - n0, sleeps))
        vz = sq.screen_row(mkrow(2, url='https://jobright.ai/jobs/info/' + Z2), (2027, 12))
        check('a bot-check page is UNSCREENED and caches no facts', vz[0] == 'UNSCREENED' and Z2 not in cache_pages(), vz)
        htmls[Z2] = '<html></html>'  # an ordinary empty page right after a bot check: still one attempt
        n0 = len(calls)
        real_fetch('https://jobright.ai/jobs/info/' + Z2)
        check('within the window an ordinary empty page is tried once, without back-off', len(calls) == n0 + 1 and not sleeps, (len(calls) - n0, sleeps))
        sq._jr_blocked[0] = time.monotonic() - sq.BOT_WINDOW - 1
        n0 = len(calls)
        real_fetch('https://jobright.ai/jobs/info/' + Z2)
        check('after the window an empty page is retried with back-off again', len(calls) == n0 + 3 and sleeps == [5, 20], (len(calls) - n0, sleeps))
        sq._jr_blocked[0] = None
    sq.JR_GAP = real_gap
    sq.fetch_jobright = fake_fetch
    check('swapped modules are restored', sq.time is time and sq.subprocess.run is not fake_run)

    # records: a pending reapply hides older records; APPLIED role keys count under any URL
    open(tmp + '/data/attempted_jobs.txt', 'w').write(
        '2026-12-01T00:00:00Z | https://x.example/1 | a|swe|t | FAILED | 1 | r\n'
        '2026-12-01T00:00:00Z | https://x.example/2 | b|swe|t | APPLIED | 1 | r\n')
    by_url, _ = sq.records()
    check('records reads the newest record per URL key', by_url['https://x.example/1'][3] == 'FAILED')
    with patched(sq.reapply, pending=lambda: {'https://x.example/1': {'ts': '2026-12-02T00:00:00Z'}}):
        check('records older than a reapply request do not count', 'https://x.example/1' not in sq.records()[0])
    roles_done = sq.applied_roles()
    check('an APPLIED role key is done under another URL', sq.done_already(dict(uk='https://y.example/9', rk='b|swe|t', source='x'), {}, roles_done)
          and not sq.done_already(dict(uk='https://y.example/9', rk='b|swe|t', source='reapply'), {}, roles_done))
    check('jobright_company reads companyResult', sq.jobright_company(page_html({}, 'Zed'))['companyName'] == 'Zed' and sq.jobright_company('') == {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('%d/%d passed' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
