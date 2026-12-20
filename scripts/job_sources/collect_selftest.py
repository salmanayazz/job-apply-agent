#!/usr/bin/env python3
"""Offline checks for collect.py and listing_filter.py: sources that are off are never run, a failed source adds no
rows, warnings mark a source partial, the kept listings go into the pipeline database once. The parsers are replaced
by stubs; no network, temp dirs only."""
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ['JOB_APPS_SCRATCH'] = os.path.join(tmp, 'scratch')
os.environ['JOB_APPS_DATA_DIR'] = os.path.join(tmp, 'data')
os.makedirs(os.environ['JOB_APPS_DATA_DIR'])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402,F401
import collect  # noqa: E402
import listing_filter  # noqa: E402
import pipeline  # noqa: E402
import sources  # noqa: E402

bad = 0


def check(name, cond, detail=''):
    global bad
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else detail)
    bad += 0 if cond else 1


ran = []
STUB = {
    'simplify': (0, 'Acme\tSoftware Intern\tToronto, ON\thttps://a.example/1\t0d\t\n', '# rows=1'),
    'simplify-issue': (0, '', '# issue rows=0'),
    'jobright-ca': (0, 'B\tSWE Intern\tToronto, ON\tOnsite\t2026-11-27T10:00Z\t1.0\thttps://jobright.ai/jobs/info/b\tx\n',
                    'WARN: pagination failed at position 50 (timeout); results may be capped'),
    'jobright-us': (2, 'C\tSWE Intern\tAustin, TX\tOnsite\t2026-11-27T10:00Z\t1.0\thttps://jobright.ai/jobs/info/c\tx\n',
                    'ERROR: no __NEXT_DATA__ found'),
    'linkedin': (0, '', 'note: ca search stopped at page 0 (HTTP 429)\nlinkedin all: listed=0'),
}


def fake_read(sid, hours):
    ran.append(sid)
    code, out, err = STUB[sid]
    collect.run_simplify = lambda limit, hours: (code, out, err)
    collect.run = lambda cmd, limit: (code, out, err)
    return real_read(sid, hours)


real_read = collect.read_source
real_run, real_run_simplify = collect.run, collect.run_simplify
collect.read_source = fake_read
sources.set_enabled('discord', False)
res = collect.read_all([], 24)
check('a source that is off is not run', 'discord' not in ran and res['discord']['state'] == 'off', ran)
check('ok source keeps its rows', res['simplify']['state'] == 'ok' and res['simplify']['rows'][0].startswith('Acme'))
check('empty source', res['simplify-issue']['state'] == 'empty')
check('parser warning = partial, rows kept', res['jobright-ca']['state'] == 'partial' and len(res['jobright-ca']['rows']) == 1)
check('non-zero exit = failed, no rows', res['jobright-us']['state'] == 'failed' and not res['jobright-us']['rows']
      and 'exit 2' in res['jobright-us']['detail'], res['jobright-us'])
check('LinkedIn stopped on its first page = failed', res['linkedin']['state'] == 'failed')
check('LinkedIn detail reads refused = partial', collect.PARTIAL_RE.search(
    'note: detail reads refused (HTTP 429): the remaining postings are printed unchecked\nlinkedin all: kept=73 unchecked=65'))
check('unchecked=0 is not partial', not collect.PARTIAL_RE.search('linkedin all: listed=10 unchecked=0 kept=3'))

sys.stdout = open(os.devnull, 'w')
code = collect.main([])
sys.stdout = sys.__stdout__
keys = {r['url_key']: r for r in pipeline.connect().execute('SELECT * FROM listings')}
check('exit 0 while some source was read', code == 0)
check('kept listings are added as new', set(keys) == {'https://a.example/1', 'https://jobright.ai/jobs/info/b'}
      and all(r['state'] == 'new' for r in keys.values()), keys)
check('country from the location or source', keys['https://jobright.ai/jobs/info/b']['country'] == 'CANADA')
sys.stdout = open(os.devnull, 'w')
collect.main([])
sys.stdout = sys.__stdout__
check('a second read adds nothing twice', pipeline.connect().execute('SELECT COUNT(*) FROM listings').fetchone()[0] == 2)
ran.clear()
collect.read_all(['jobright-us'], 24)
check('--only runs just that source', ran == ['jobright-us'], ran)
for sid in ('simplify', 'simplify-issue', 'jobright-ca', 'linkedin'):
    sources.set_enabled(sid, False)
sys.stdout = open(os.devnull, 'w')
check('exit 2 when every source that is on failed', collect.main([]) == 2)
sys.stdout = sys.__stdout__
for sid in sources.SOURCES:
    sources.set_enabled(sid, True)

# --hours: Simplify's README ages are whole days (24 h = 0d only; 168 h = 0d..6d)
cmds = []
collect.run = lambda cmd, limit: (cmds.append(cmd), (0, '', ''))[1]
real_run_simplify(10, 24)
real_run_simplify(10, 168)
check('Simplify README ages follow --hours', cmds[1][-1] == '0d' and cmds[3][-1] == '0d,1d,2d,3d,4d,5d,6d', cmds)
collect.run = real_run

# listing_filter: titles, flags, Discord kinds, duplicates, records, sources that are off
rows = (listing_filter.parse('simplify', ['A\tSoftware Intern\tToronto, ON\thttps://x.example/1\t0d\t',
                                          'B\tSoftware Intern\tNYC\thttps://x.example/2\t0d\tclosed',
                                          'C\tMarketing Intern\tNYC\thttps://x.example/3\t0d\t'])
        + listing_filter.parse('discord', ['D\tSWE Intern\tNYC\t\t2026-11-27T10:00Z\t1\thttps://x.example/4\ts\tnew_grad',
                                           'E\tSWE Intern\tNYC\t\t2026-11-27T10:00Z\t1\thttps://x.example/5\ts\tintern'])
        + listing_filter.parse('linkedin', ['A\tSoftware Intern\tToronto, Ontario, Canada\t\t2026-11-27T10:00Z\t1\thttps://l.example/1\ts']))
kept, stats = listing_filter.keep(rows)
check('filter keeps software internships only', [k['company'] for k in kept] == ['A', 'E'], (kept, stats))
check('the same company and title from LinkedIn is a duplicate', stats.get('dup-company-title') == 1, stats)
os.makedirs(config.DATA_DIR, exist_ok=True)
with open(os.path.join(config.DATA_DIR, 'attempted_jobs.txt'), 'a') as f:
    f.write('2026-11-27T22:09:09Z | https://x.example/5 | e|swe intern|nyc | FAILED | 1 | x\n')
kept, stats = listing_filter.keep(rows)
check('a listing with a record is dropped', [k['company'] for k in kept] == ['A'] and stats.get('has-record:FAILED') == 1, stats)
sources.set_enabled('simplify', False)
kept, stats = listing_filter.keep(rows)
check('rows of a source that is off are dropped', 'simplify' not in [k['source'] for k in kept] and stats.get('source-off:simplify') == 2, stats)
sources.set_enabled('simplify', True)
print('OK: 0 failed' if not bad else 'FAILED: %d' % bad)
sys.exit(1 if bad else 0)
