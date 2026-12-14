#!/usr/bin/env python3
"""Which job sources a run reads: the owner turns each one on or off in the review UI. Standard library only.

  sources.py list               every source: id, on/off, name, what it is (tab separated)
  sources.py enabled            the ids of the sources that are on, one per line
  sources.py is-on ID           exit 0 if the source is on, 1 if off
  sources.py set ID on|off      turn one on or off
  sources.py json               every source as JSON (what the UI shows)

A source that is off is not run by collect.py (the one script a run uses to read the sources), which also deletes its
old output file, and build_queue.py and screen_queue.py drop its rows, so a stale file cannot bring it back. Sources are on unless turned off. Kept in data/sources.json ({id: true|false});
ids not in SOURCES are ignored.
"""
import datetime
import json
import os
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
PATH = os.path.join(DATA, 'sources.json')

# id -> (name, description). The ids are the "source" column of queue.tsv (build_queue.py).
SOURCES = {
    'simplify': ('Simplify README', 'SimplifyJobs internship list on GitHub (simplify_parse.py)'),
    'simplify-issue': ('Simplify issues', "New listings submitted as issues on Simplify's repo, before they are merged (simplify_issues.py)"),
    'jobright-ca': ('Jobright Canada', 'Jobright SWE intern list, Canada (jobright_parse.py ca)'),
    'jobright-us': ('Jobright US', 'Jobright SWE intern list, US, plus its GitHub list when the page is full (jobright_parse.py us)'),
    'discord': ('Discord', "The owner's Discord job channels (discord_parse.py --browser)"),
    'linkedin': ('LinkedIn', 'LinkedIn internship search, Canada and US, read signed out; applied through the agent '
                             "browser's LinkedIn sign-in (linkedin_parse.py all)"),
}


class Err(Exception):
    pass


def _saved():
    try:
        with open(PATH, encoding='utf-8') as f:
            d = json.load(f)
        return d.get('enabled', {}) if isinstance(d, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def enabled_map():
    s = _saved()
    return {k: s.get(k) is not False for k in SOURCES}


def is_on(sid):
    return enabled_map().get(sid, True)  # rows from a source this file does not know (e.g. reapply) are kept


def all_sources():
    s, on = _saved(), enabled_map()
    meta = s.get('_changed', {}) if isinstance(s.get('_changed'), dict) else {}
    return [{'id': k, 'name': n, 'description': d, 'enabled': on[k], 'changed_at': meta.get(k)}
            for k, (n, d) in SOURCES.items()]


def set_enabled(sid, on):
    if sid not in SOURCES:
        raise Err('unknown source %r (known: %s)' % (sid, ', '.join(SOURCES)))
    s = _saved()
    s[sid] = bool(on)
    ch = s.get('_changed') if isinstance(s.get('_changed'), dict) else {}
    ch[sid] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    s['_changed'] = ch
    os.makedirs(DATA, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA, prefix='.sources.')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'enabled': s}, f, indent=1, sort_keys=True)
    os.replace(tmp, PATH)
    return next(x for x in all_sources() if x['id'] == sid)


def main(argv):
    cmd = argv[0] if argv else 'list'
    if cmd == 'list':
        for x in all_sources():
            print('\t'.join((x['id'], 'on' if x['enabled'] else 'off', x['name'], x['description'])))
    elif cmd == 'enabled':
        for x in all_sources():
            if x['enabled']:
                print(x['id'])
    elif cmd == 'json':
        print(json.dumps(all_sources(), indent=1))
    elif cmd == 'is-on' and len(argv) == 2:
        if argv[1] not in SOURCES:
            raise Err('unknown source %r' % argv[1])
        return 0 if is_on(argv[1]) else 1
    elif cmd == 'set' and len(argv) == 3 and argv[2] in ('on', 'off'):
        x = set_enabled(argv[1], argv[2] == 'on')
        print('%s %s' % (x['id'], 'on' if x['enabled'] else 'off'))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Err as e:
        print('error: %s' % e, file=sys.stderr)
        sys.exit(2)
