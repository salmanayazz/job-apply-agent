#!/usr/bin/env python3
"""Read the job sources and add their new listings to the pipeline database.

Usage: collect.py [--hours 24] [--only ID,ID] [--dry-run]

1. Runs the parser of each source that is on in the review UI (sources.py), all at the same time, each with a time
   limit. A source that is off is not run.
2. listing_filter.py keeps the software internships not handled yet; the rest go into data/pipeline.db as new
   listings (pipeline.insert_new), where the screener picks them up. --dry-run prints them instead.

Prints one line per source:  SOURCE <tab> id <tab> off|ok|empty|partial|failed <tab> rows=N <tab> detail
then  listings=N new=N skipped={...}.
'failed' = the source could not be read; 'partial' = read, but its parser warned that rows may be missing;
'empty' = read, nothing new. Exit 0 unless no source that is on could be read (exit 2).
--only reads just those sources. --hours N looks back N hours in every source; Simplify's README gives ages in whole
days, so it is read to ceil(N/24)-1 days.
"""
import argparse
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

PY = sys.executable or 'python3'
SIMPLIFY_README = 'https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md'

# id -> time limit in seconds
LIMITS = {
    'simplify': 180,
    'simplify-issue': 120,
    'jobright-ca': 300,
    'jobright-us': 300,
    'discord': 600,
    'linkedin': 2400,  # LinkedIn rate-limits and the parser backs off; can take 10+ minutes
}
# stderr lines that mean the source was read but rows may be missing
PARTIAL_RE = re.compile(r'^(WARN|WARNING)\b|pagination failed|MAX_PAGES|scroll limit|search stopped at page [1-9]|'
                        r'printed unchecked|\bunchecked=[1-9]', re.I | re.M)
# stderr lines that mean nothing useful was read even with exit 0
FAILED_RE = re.compile(r'search stopped at page 0\b', re.I)


def commands(sid, hours):
    s = config.script
    h = '%g' % hours
    return {
        'simplify-issue': [PY, s('simplify_issues.py'), h],
        'jobright-ca': [PY, s('jobright_parse.py'), 'ca', h],
        'jobright-us': [PY, s('jobright_parse.py'), 'us', h],
        'discord': [PY, s('discord_parse.py'), h],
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
    os.makedirs(config.SCRATCH, exist_ok=True)
    html = os.path.join(config.SCRATCH, 'readme.html')
    code, _, err = run(['curl', '-sSfL', '-A', 'Mozilla/5.0', '-m', '60', '-o', html, SIMPLIFY_README], 90)
    if code:
        return code, '', 'README download failed: ' + err
    # the README gives ages in whole days: 0d = posted today (the only rows inside a 24-hour window), 1d = yesterday ...
    ages = ','.join('%dd' % d for d in range(max(0, math.ceil(hours / 24) - 1) + 1))
    return run([PY, config.script('simplify_parse.py'), html, ages], limit)


def read_source(sid, hours):
    """Run one source's parser: {id, state, rows (printed lines), secs, detail}."""
    t0 = time.time()
    code, out, err = run_simplify(LIMITS[sid], hours) if sid == 'simplify' else run(commands(sid, hours), LIMITS[sid])
    rows = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith('#')]
    if code != 0 or FAILED_RE.search(err):
        state, rows = 'failed', []
    elif PARTIAL_RE.search(err):
        state = 'partial'
    else:
        state = 'ok' if rows else 'empty'
    detail = ' | '.join(ln.strip() for ln in err.splitlines() if ln.strip())
    detail = ' | '.join(detail.split(' | ')[-3:])[:400]
    if code and code not in (124, 127):
        detail = ('exit %d: ' % code) + detail
    return dict(id=sid, state=state, rows=rows, secs=round(time.time() - t0), detail=detail)


def read_all(only, hours):
    """Read the sources that are on (all, or those in only) at the same time: {id: result} in LIMITS order."""
    on = sources.enabled_map()
    results, threads = {}, []
    for sid in LIMITS:
        if only and sid not in only:
            continue
        if not on.get(sid, True):
            results[sid] = dict(id=sid, state='off', rows=[], secs=0, detail='turned off in the review UI')
            continue

        def work(sid=sid):
            try:
                results[sid] = read_source(sid, hours)
            except Exception as e:  # a bug in one source must not stop the others
                results[sid] = dict(id=sid, state='failed', rows=[], secs=0, detail='collect.py: %s' % e)
        t = threading.Thread(target=work)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    return {sid: results[sid] for sid in LIMITS if sid in results}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--hours', type=float, default=24.0)
    ap.add_argument('--only', default='', help='comma-separated source ids')
    ap.add_argument('--dry-run', action='store_true', help='print the new listings instead of adding them')
    a = ap.parse_args(argv)
    only = [x.strip() for x in a.only.split(',') if x.strip()]
    for x in only:
        if x not in LIMITS:
            ap.error('unknown source %r (known: %s)' % (x, ', '.join(LIMITS)))
    import listing_filter
    results = read_all(only, a.hours)
    rows = []
    for sid, r in results.items():
        print('SOURCE\t%s\t%s\trows=%d\t%s' % (sid, r['state'], len(r['rows']), r['detail']))
        rows += listing_filter.parse(sid, r['rows'])
    kept, stats = listing_filter.keep(rows)
    if a.dry_run:
        for x in kept:
            print('\t'.join(x[k] for k in ('country', 'company', 'title', 'location', 'url', 'source')))
        new = 0
    else:
        import pipeline
        new = pipeline.insert_new(kept)
    print('listings=%d new=%d skipped=%s' % (len(kept), new, stats))
    tried = [r for r in results.values() if r['state'] != 'off']
    return 2 if tried and all(r['state'] == 'failed' for r in tried) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
