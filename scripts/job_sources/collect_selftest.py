#!/usr/bin/env python3
"""Offline checks for collect.py: sources that are off are never run and lose their old file, a failed source loses its
file, warnings mark a source partial. The parsers are replaced by stubs; no network, temp dirs only."""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ['JOB_APPS_SCRATCH'] = os.path.join(tmp, 'scratch')
os.environ['JOB_APPS_DATA_DIR'] = os.path.join(tmp, 'data')
os.makedirs(os.environ['JOB_APPS_SCRATCH'])
os.makedirs(os.environ['JOB_APPS_DATA_DIR'])
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402,F401
import collect  # noqa: E402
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
    'jobright-us': (2, '', 'ERROR: no __NEXT_DATA__ found'),
    'linkedin': (0, '', 'note: ca search stopped at page 0 (HTTP 429)\nlinkedin all: listed=0'),
}


def fake_read(sid, hours):
    ran.append(sid)
    code, out, err = STUB[sid]
    collect.run_simplify = lambda limit, hours: (code, out, err)
    collect.run = lambda cmd, limit: (code, out, err)
    return real_read(sid, hours)


real_read = collect.read_source
real_run_simplify = collect.run_simplify
collect.read_source = fake_read
scr = os.environ['JOB_APPS_SCRATCH']
for f in ('discord.tsv', 'jr_us.tsv'):
    with open(os.path.join(scr, f), 'w') as fh:
        fh.write('stale\trow\n')
sources.set_enabled('discord', False)
code = collect.main(['--no-queue'])
st = {r['id']: r for r in json.load(open(os.path.join(scr, 'sources_status.json')))}
check('a source that is off is not run', 'discord' not in ran and st['discord']['state'] == 'off', ran)
check('and its old file is deleted', not os.path.exists(os.path.join(scr, 'discord.tsv')))
check('ok source writes its rows', st['simplify']['state'] == 'ok' and st['simplify']['rows'] == 1
      and open(os.path.join(scr, 'simplify_readme.tsv')).read().startswith('Acme'))
check('empty source', st['simplify-issue']['state'] == 'empty')
check('parser warning = partial, rows kept', st['jobright-ca']['state'] == 'partial' and st['jobright-ca']['rows'] == 1)
check('non-zero exit = failed, stale file deleted', st['jobright-us']['state'] == 'failed'
      and not os.path.exists(os.path.join(scr, 'jr_us.tsv')) and 'exit 2' in st['jobright-us']['detail'], st['jobright-us'])
check('LinkedIn stopped on its first page = failed', st['linkedin']['state'] == 'failed')
check('exit 0 while some source was read', code == 0)
check('LinkedIn detail reads refused = partial', collect.PARTIAL_RE.search(
    'note: detail reads refused (HTTP 429): the remaining postings are printed unchecked\nlinkedin all: kept=73 unchecked=65'))
check('unchecked=0 is not partial', not collect.PARTIAL_RE.search('linkedin all: listed=10 unchecked=0 kept=3'))
ran.clear()
collect.main(['--no-queue', '--only', 'jobright-us'])
check('--only runs just that source', ran == ['jobright-us'], ran)
for sid in ('simplify', 'simplify-issue', 'jobright-ca', 'linkedin'):
    sources.set_enabled(sid, False)
check('exit 2 when every source that is on failed', collect.main(['--no-queue']) == 2)
check('build_queue reads every file collect writes', all(
    f in open(config.script('build_queue.py')).read() for f, _ in collect.FILES.values()))
# --hours: Simplify's README ages are whole days (24 h = 0d only; 168 h = 0d..6d)
cmds = []
collect.run = lambda cmd, limit: (cmds.append(cmd), (0, '', ''))[1]
real_run_simplify(10, 24)
real_run_simplify(10, 168)
check('Simplify README ages follow --hours', cmds[1][-1] == '0d' and cmds[3][-1] == '0d,1d,2d,3d,4d,5d,6d', cmds)
# --newest-first: posted time alone decides the order; the default keeps CANADA first
import build_queue  # noqa: E402
for sid in ('simplify', 'simplify-issue', 'jobright-ca', 'linkedin'):
    sources.set_enabled(sid, True)
for f in collect.FILES.values():
    if os.path.exists(os.path.join(scr, f[0])):
        os.remove(os.path.join(scr, f[0]))
with open(os.path.join(scr, 'jr_us.tsv'), 'w') as fh:
    fh.write('NewUS\tSoftware Intern\tAustin, TX\tOnsite\t2026-11-27T10:00Z\t1.0\thttps://jobright.ai/jobs/info/aaa\tx\n')
with open(os.path.join(scr, 'jr_ca.tsv'), 'w') as fh:
    fh.write('OldCA\tSoftware Intern\tToronto, ON\tOnsite\t2026-11-26T10:00Z\t25.0\thttps://jobright.ai/jobs/info/bbb\tx\n')
sys.stdout = open(os.devnull, 'w')
build_queue.main()
first = open(build_queue.OUT).read().split('\n')[0].split('\t')[2]
build_queue.main(newest_first=True)
second = open(build_queue.OUT).read().split('\n')[0].split('\t')[2]
sys.stdout = sys.__stdout__
check('default queue order: CANADA first', first == 'OldCA', first)
check('--newest-first: newest first, CANADA not grouped', second == 'NewUS', second)
print('OK: 0 failed' if not bad else 'FAILED: %d' % bad)
sys.exit(1 if bad else 0)
