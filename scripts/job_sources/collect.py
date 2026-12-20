#!/usr/bin/env python3
"""Read every job source that is on, then build the run's queue from them (one command for all of Phase 1's reading).

Usage: collect.py [--hours 24] [--only ID,ID] [--no-queue] [--newest-first]

1. For each source that is on in the review UI (sources.py), runs its parser, all at the same time, each with a
   time limit, and writes its rows to <scratch>/<file> (the names build_queue.py reads). A source that is off is not
   run at all. Its file, and that of a source that failed, is deleted, so no rows from an earlier run are used.
2. Runs build_queue.py, which filters (software titles, closed / no-sponsorship / citizenship flags, Discord
   intern rows only), de-duplicates across sources (URL key, role key, and company|title for LinkedIn rows) and
   against the records, and writes <scratch>/queue.tsv, CANADA first, newest first.

Prints one line per source:  SOURCE <tab> id <tab> off|ok|empty|partial|failed <tab> rows=N <tab> detail
then build_queue.py's queue_rows= and skipped= lines. Also writes <scratch>/sources_status.json.
'failed' = the source could not be read (list it as unread); 'partial' = read, but its parser warned that rows may be
missing (say so); 'empty' = read, nothing new. Exit 0 unless no source that is on could be read (exit 2).
--only runs just those sources (for a retry by hand; the rest keep their files); --no-queue skips step 2.
--newest-first sorts the queue by posted time only, newest first (default: CANADA first, then newest first).
--hours N looks back N hours in every source; Simplify's README gives ages in whole days, so it is read to ceil(N/24)-1 days.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import sources  # noqa: E402

SCR = config.SCRATCH
PY = sys.executable or 'python3'
SIMPLIFY_README = 'https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md'

# id -> (output file build_queue.py reads, time limit in seconds)
FILES = {
    'simplify': ('simplify_readme.tsv', 180),
    'simplify-issue': ('simplify_issues.tsv', 120),
    'jobright-ca': ('jr_ca.tsv', 300),
    'jobright-us': ('jr_us.tsv', 300),
    'discord': ('discord.tsv', 600),
    'linkedin': ('linkedin.tsv', 2400),  # LinkedIn rate-limits and the parser backs off; can take 10+ minutes
}
# stderr lines that mean the source was read but rows may be missing
PARTIAL_RE = re.compile(r'^(WARN|WARNING)\b|pagination failed|MAX_PAGES|scroll limit|search stopped at page [1-9]|'
                        r'printed unchecked|\bunchecked=[1-9]', re.I | re.M)
# stderr lines that mean nothing useful was read even with exit 0
FAILED_RE = re.compile(r'search stopped at page 0\b', re.I)


def commands(sid, hours):
    s = lambda name: config.script(name)
    h = '%g' % hours
    return {
        'simplify': None,  # two steps, see run_simplify
        'simplify-issue': [PY, s('simplify_issues.py'), h],
        'jobright-ca': [PY, s('jobright_parse.py'), 'ca', h],
        'jobright-us': [PY, s('jobright_parse.py'), 'us', h],
        'discord': [PY, s('discord_parse.py'), '--browser', h],
        'linkedin': [PY, s('linkedin_parse.py'), 'all', h],
    }[sid]


def run(cmd, limit):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode('utf-8', 'replace') if isinstance(e.stdout, bytes) else (e.stdout or '')
        return 124, out, 'timed out after %ds' % limit
    except OSError as e:
        return 127, '', str(e)


def run_simplify(limit, hours):
    html = os.path.join(SCR, 'readme.html')
    code, _, err = run(['curl', '-sSfL', '-A', 'Mozilla/5.0', '-m', '60', '-o', html, SIMPLIFY_README], 90)
    if code:
        return code, '', 'README download failed: ' + err
    # the README gives ages in whole days: 0d = posted today (the only rows inside a 24-hour window), 1d = yesterday ...
    ages = ','.join('%dd' % d for d in range(max(0, math.ceil(hours / 24) - 1) + 1))
    return run([PY, config.script('simplify_parse.py'), html, ages], limit)


def read_source(sid, hours):
    fname, limit = FILES[sid]
    path = os.path.join(SCR, fname)
    t0 = time.time()
    code, out, err = run_simplify(limit, hours) if sid == 'simplify' else run(commands(sid, hours), limit)
    rows = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith('#')]
    err_lines = [ln.strip() for ln in err.splitlines() if ln.strip()]
    if code != 0 or FAILED_RE.search(err):
        state = 'failed'
    elif PARTIAL_RE.search(err):
        state = 'partial'
    else:
        state = 'ok' if rows else 'empty'
    if state == 'failed':
        rows = []
        if os.path.exists(path):
            os.remove(path)
    else:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(''.join(r + '\n' for r in rows))
    detail = ' | '.join(err_lines[-3:])[:400]
    if code and code not in (124, 127):
        detail = ('exit %d: ' % code) + detail
    return dict(id=sid, state=state, rows=len(rows), secs=round(time.time() - t0), detail=detail)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--hours', type=float, default=24.0)
    ap.add_argument('--only', default='', help='comma-separated source ids')
    ap.add_argument('--no-queue', action='store_true')
    ap.add_argument('--newest-first', action='store_true', help='sort the queue by posted time only (no CANADA-first grouping)')
    a = ap.parse_args(argv)
    os.makedirs(SCR, exist_ok=True)
    only = [x.strip() for x in a.only.split(',') if x.strip()]
    for x in only:
        if x not in FILES:
            ap.error('unknown source %r (known: %s)' % (x, ', '.join(FILES)))
    on = sources.enabled_map()
    results, threads = {}, []
    for sid in FILES:
        if only and sid not in only:
            continue
        if not on.get(sid, True):
            p = os.path.join(SCR, FILES[sid][0])
            if os.path.exists(p):
                os.remove(p)
            results[sid] = dict(id=sid, state='off', rows=0, secs=0, detail='turned off in the review UI')
            continue

        def work(sid=sid):
            try:
                results[sid] = read_source(sid, a.hours)
            except Exception as e:  # a bug in one source must not stop the others
                results[sid] = dict(id=sid, state='failed', rows=0, secs=0, detail='collect.py: %s' % e)
        t = threading.Thread(target=work)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    order = [sid for sid in FILES if sid in results]
    for sid in order:
        r = results[sid]
        print('SOURCE\t%s\t%s\trows=%d\t%s' % (sid, r['state'], r['rows'], r['detail']))
    with open(os.path.join(SCR, 'sources_status.json'), 'w', encoding='utf-8') as f:
        json.dump([results[s] for s in order], f, indent=1)
    sys.stdout.flush()
    if not a.no_queue:
        import build_queue
        build_queue.main(newest_first=a.newest_first)
    tried = [r for r in results.values() if r['state'] != 'off']
    return 2 if tried and all(r['state'] == 'failed' for r in tried) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
