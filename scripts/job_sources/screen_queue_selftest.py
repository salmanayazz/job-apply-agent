#!/usr/bin/env python3
"""Self-test for screen_queue.py and prescreen.py: lazy `next`, the page-facts cache, no-data pages, cooldown, failures.
No network (fetch and curl are faked), temp folders only."""
import contextlib
import io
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
import prescreen  # noqa: E402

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


recorded = []
real_fetch = sq.fetch_jobright
sq.fetch_jobright = fake_fetch
sq.resume_grad = lambda: (2027, 12)
sq.record_ineligible = lambda row, reason, run_log='': (recorded.append((row['uk'], reason)), '')[1]
sq.reapply.queue_rows = lambda: []
sq.sources.is_on = lambda s: True


def mkrow(i, source='jobright-ca', country='CANADA', url=None):
    u = url or 'https://jobright.ai/jobs/info/' + IDS[i]
    return dict(idx=i + 1, country=country, company='Co%d' % (i + 1), title='SWE Intern', location='Toronto', url=u,
                posted='2026-12-18T00:00Z', source=source, uk=u, rk='co%d|swe intern|toronto' % (i + 1))


def qline(r):
    return '\t'.join(str(r[k]) for k in ('idx', 'country', 'company', 'title', 'location', 'url', 'posted', 'source', 'uk', 'rk'))


def write_queue(name, rows):
    path = '%s/%s.tsv' % (tmp, name)
    open(path, 'w').write(''.join(qline(r) + '\n' for r in rows))
    return path


Q = write_queue('queue', [mkrow(i) for i in range(4)] + [mkrow(9, source='simplify', country='US', url='https://ex.com/j/1')])


def run(cmd, n=1, dry_run=False, queue=None):
    a = sq.argparse.Namespace(queue=queue or Q, since=None, n=n, run_log=None, dry_run=dry_run)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        getattr(sq, 'cmd_' + cmd)(a)
    return out.getvalue()


try:
    fetches.clear()
    out = run('remaining')
    check('remaining does no network', not fetches and 'remaining=5' in out, (fetches, out))

    out = run('next')
    lines = out.splitlines()
    check('next skips a rule SKIP and records it', recorded and recorded[0][0].endswith(IDS[0]) and lines[0].startswith('SKIPPED\t1\tCo1'), (recorded, out))
    check('next prints the chosen row (ROW prefix) with its sentences', lines[1].startswith('ROW\t2\tCANADA\tCo2\t') and 'SCREEN\tOK' in out
          and 'FLAGS\tEDU_SNIPPET' in out and 'SENTENCE\tMust graduate between Dec 2027 and May 2028.' in out and 'Python.' not in out, out)
    check('next screened lazily (only the rows it had to pass)', fetches == IDS[:2], fetches)

    fetches.clear()
    out2 = run('next')
    check('a pass is cached: a second call does not refetch it', not fetches and 'SENTENCE\tMust graduate' in out2, (fetches, out2))
    check('the skip came from the cache too', recorded[-1][0].endswith(IDS[0]))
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
    same = all(sq.screen_row(mkrow(i), (2027, 12)) == sq.decide(mkrow(i), PAGES[IDS[i]], (2027, 12)) for i in range(5))
    d = mkrow(9, source='simplify', country='US', url='https://ex.com/j/1')
    check('screen_row returns decide()\'s pair', same and sq.screen_row(d, (2027, 12)) == sq.decide(d, None, (2027, 12)))

    # reapply rows are never fetched
    fetches.clear()
    rr = mkrow(3, source='reapply')
    p = sq.screen_page(rr)
    empty = write_queue('empty', [])
    with patched(sq.reapply, queue_rows=lambda: [rr]):
        out = run('next', queue=empty)
    check('a Jobright reapply row is NOT_SCREENED and never fetched', p['status'] == 'NOT_SCREENED' and not fetches
          and 'SCREEN\tNOT_SCREENED\treapply' in out and 'FLAGS' not in out and out.startswith('ROW\t4\t'), (p, fetches, out))

    # other sources pass
    out = run('next', queue=write_queue('direct', [d]))
    check('a non-Jobright row passes as NOT_SCREENED', 'SCREEN\tNOT_SCREENED' in out and 'FLAGS' not in out, out)

    # no-data page: not cached, applied to, retried on a later call
    fetches.clear()
    Q2 = write_queue('nodata', [mkrow(2)])
    out = run('next', queue=Q2)
    check('a no-data row is still printed, marked NO_DATA', 'SCREEN\tNO_DATA' in out and 'FLAGS' not in out, out)
    check('a no-data page is not cached as a result', IDS[2] not in cache_pages())
    run('next', queue=Q2)
    check('a no-data page is fetched again on a later call', fetches.count(IDS[2]) == 2, fetches)

    # failed record: RECORD_FAILED, no loop, retried on the next call
    fails = []
    Q3 = write_queue('recfail', [mkrow(0), mkrow(3)])
    with patched(sq, record_ineligible=lambda row, reason, run_log='': fails.append(row['uk']) or 'lock\ttimeout\nboom'):
        out = run('next', queue=Q3)
        out_b = run('next', queue=Q3)
        out_none = run('next', queue=write_queue('recfail1', [mkrow(0)]))
    check('a failed record prints RECORD_FAILED (one line, tab fields) and moves on',
          out.splitlines()[0].startswith('RECORD_FAILED\t1\tCo1\tSWE Intern\thttps://jobright.ai/') and out.splitlines()[0].endswith('lock timeout boom')
          and out.count('\n') >= 3 and 'ROW\t4\t' in out and 'SKIPPED' not in out, out)
    check('the failed row is tried again on the next call, not looped', len(fails) == 3 and fails[0] == fails[1], fails)
    check('NONE says when a record failed', out_none.splitlines()[-1].startswith('NONE') and 'could not be recorded' in out_none and 'RECORD_FAILED' in out_none, out_none)

    # --dry-run records nothing
    before = len(recorded)
    out = run('next', dry_run=True)
    check('--dry-run records nothing and says so', len(recorded) == before and out.splitlines()[0].startswith('SKIPPED')
          and out.splitlines()[0].endswith('(dry run)'), (recorded, out))

    # -n 2 and NONE
    Q4 = write_queue('two', [mkrow(1), mkrow(3), mkrow(4)])
    out = run('next', n=2, queue=Q4)
    check('-n 2 prints two rows', out.count('ROW\t') == 2 and 'ROW\t5' not in out, out)
    out = run('next', queue=write_queue('onlyskip', [mkrow(0)]))
    check('NONE when every row is skipped', out.splitlines()[-1] == 'NONE: every queue row is recorded or skipped', out)

    # the cache is best effort
    for bad in ('[1, 2]', '{"pages": [1], "failed": 5}', '{"pages": {"%s": "junk", "%s": {"facts": 3, "ts": 1}}}' % (IDS[3], IDS[1]), 'not json {'):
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
            out = run('next', queue=Q4)
            ok = 'ROW\t2' in out
            sq.cache_update(page={'z': {'ts': time.time(), 'facts': {'a': 1}}}, failed={'z': time.time()})
        except Exception as ex:  # noqa: BLE001
            ok = False
            print(ex)
    check('a failed cache write does not raise', ok)

    # cache_update from several threads keeps every key
    open(sq.CACHE, 'w').write('{}')
    ts = [threading.Thread(target=sq.cache_update, kwargs=dict(page={'t%02d' % i: dict(ts=time.time(), facts={'k': i})})) for i in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check('threads calling cache_update keep every key', set('t%02d' % i for i in range(16)) <= set(cache_pages()), sorted(cache_pages()))
    sq.cache_update(page={'old': dict(ts=time.time() - 15 * 86400, facts={'k': 1})})
    check('entries older than 14 days are dropped on write', 'old' not in cache_pages())
    c1 = sq.cache_load()
    check('the parsed cache is reused until the file changes', sq.cache_load() is c1)

    # the real fetch with fake curl/time: batch cooldown only in screen_page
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
    rowx = mkrow(0, url=ux)
    PAGES_OK = {'jobTitle': 'SWE Intern', 'qualifications': {'mustHave': ['Python.']}}
    htmls[Y] = page_html(PAGES_OK, 'Beta Inc', 'This job has closed')
    with patched(sq, subprocess=types.SimpleNamespace(run=fake_run), time=fake_time, fetch_jobright=real_fetch):
        r1 = real_fetch(ux)
        n1 = len(calls)
        check('an empty page returns {} and is noted as failed', r1[0] == {} and X in sq.cache_load()['failed'] and n1 == 3, (r1, n1))
        real_fetch(ux)
        check('fetch_jobright itself has no cooldown (other callers retry as before)', len(calls) == 2 * n1, len(calls))
        p = sq.screen_page(rowx, (2027, 12), batch=True)
        check('batch screen_page within the cooldown is NO_DATA without fetching', p['status'] == 'NO_DATA' and len(calls) == 2 * n1
              and X not in cache_pages(), (p, len(calls)))
        out = run('next', queue=write_queue('cool', [rowx]))
        check('next ignores the cooldown and fetches', len(calls) == 3 * n1 and 'SCREEN\tNO_DATA' in out, (len(calls), out))
        c = json.load(open(sq.CACHE))
        c['failed'][X] = time.time() - sq.FAIL_COOLDOWN - 1
        json.dump(c, open(sq.CACHE, 'w'))
        sq.screen_page(rowx, (2027, 12), batch=True)
        check('after the cooldown the batch fetches again', len(calls) == 4 * n1, len(calls))
        # a page that loads: closed flag and company come from the HTML and are cached
        py = mkrow(1, url='https://jobright.ai/jobs/info/' + Y)
        p = sq.screen_page(py, (2027, 12))
        ent = cache_pages()[Y]
        check('a loaded page caches the closed flag from the HTML and the company',
              p['verdict'] == 'SKIP' and p['reason'].startswith('CLOSED') and ent['closed'] is True and ent['company'] == 'Beta Inc'
              and p['company'] == 'Beta Inc', (p, ent))
        # a bot-check page: no back-off, nothing cached as facts, later fetches also make a single attempt
        BOT = '<html><head><title>Security check | Jobright</title></head><body>checking</body></html>'
        sleeps = []
        fake_time.sleep = lambda x: sleeps.append(x) if x else None  # the 0 s gap sleeps do not count
        Z1, Z2 = '2' * 24, '3' * 24
        htmls[Z1] = htmls[Z2] = BOT
        n0 = len(calls)
        sq._jr_blocked[0] = None
        rz = real_fetch('https://jobright.ai/jobs/info/' + Z1)
        check('a bot-check page: one attempt, no back-off, empty result, noted as failed',
              rz[0] == {} and len(calls) == n0 + 1 and not sleeps and Z1 in sq.cache_load()['failed'], (rz[0], len(calls) - n0, sleeps))
        pz = sq.screen_page(mkrow(2, url='https://jobright.ai/jobs/info/' + Z2), (2027, 12))
        check('a bot-check page is NO_DATA and caches no facts', pz['status'] == 'NO_DATA' and Z2 not in cache_pages(), pz)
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

    # rule helpers
    jr_t = {'jobSummary': 'x'}
    check('page_flags: "Systems" is not a master\'s title', sq.page_flags(jr_t, [], 'Embedded Systems Intern') == [])
    check('page_flags: MS and PhD titles', sq.page_flags(jr_t, [], 'MS Software Intern') == ['TITLE_MASTERS']
          and sq.page_flags(jr_t, [], 'PhD Research Intern') == ['TITLE_PHD'] and sq.page_flags(jr_t, [], 'BS/MS Intern') == [])
    es = sq.edu_sentences({'qualifications': {'mustHave': ['Expected to work 40 hours.', 'Master the stack.', "Master's degree preferred.",
                                                           'Expected graduation in 2028.', 'Expected graduation in 2028.']}})
    check('edu_sentences: tighter, no repeats', es == ["Master's degree preferred.", 'Expected graduation in 2028.'], es)
    check('edu_sentences keeps the cap', len(sq.edu_sentences({'qualifications': {'mustHave': ['Graduating %d.' % i for i in range(10)]}})) == 6)

    # prescreen.py prints the company
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), patched(sys, argv=['prescreen.py', IDS[1], 'https://jobright.ai/jobs/info/' + IDS[2]]):
        prescreen.main()
    ls = buf.getvalue().splitlines()
    check('prescreen prints id, company, title, flags and sentences', ls[0].startswith(IDS[1] + ' | Acme Corp | SWE Intern | ')
          and 'EDU_SNIPPET' in ls[0] and 'Must graduate' in ls[0] and 'NO_DATA' in ls[1] and ls[1].startswith(IDS[2]), buf.getvalue())
    check('jobright_company reads companyResult', sq.jobright_company(page_html({}, 'Zed'))['companyName'] == 'Zed' and sq.jobright_company('') == {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print('%d/%d passed' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
