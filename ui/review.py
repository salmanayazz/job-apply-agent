#!/usr/bin/env python3
"""CLI for the review UI. Prints JSON only; errors are {"error": ...} with exit code 1. See ui/README.md.
Commands: rounds, list, get, set, audit, reapply, cancel-reapply, applied-by-hand, fetch-posting, snapshot,
attach-resume, sources, source, import, serve."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store


def out(o):
    print(json.dumps(o, indent=2, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('rounds', help='every round (run) with its counts, newest first')
    p.add_argument('--last', type=int, help='only the newest N rounds')
    p = sub.add_parser('list', help='attempts, newest first')
    p.add_argument('--run', help='one round (run log name, e.g. 2026-11-21T05-35-41Z)')
    p.add_argument('--q', help='search company, role and location across all rounds')
    p.add_argument('--status', choices=[g.replace(' ', '_') for g in store.GROUPS])
    p.add_argument('--audited', choices=('yes', 'no'), help='only attempts that are (yes) or are not (no) audited')
    p = sub.add_parser('get'); p.add_argument('id'); p.add_argument('--no-text', action='store_true')
    p = sub.add_parser('set'); p.add_argument('id'); p.add_argument('--verdict', choices=store.VERDICTS)
    p.add_argument('--notes')
    p = sub.add_parser('audit', help='set the audited check: the results were looked at and are right, or the problem was dealt with')
    p.add_argument('id'); p.add_argument('--by', choices=store.AUDITORS, default='claude')
    p.add_argument('--note', help='what was checked, or what was fixed'); p.add_argument('--clear', action='store_true')
    p = sub.add_parser('applied-by-hand', help='the owner applied by hand: record it so no run applies again, with the job details')
    p.add_argument('id', nargs='?', help='an attempt of that listing (else give --url)'); p.add_argument('--url', default='')
    p.add_argument('--company', default=''); p.add_argument('--role', default=''); p.add_argument('--location', default='')
    p.add_argument('--note', default='')
    p = sub.add_parser('fetch-posting', help='fetch the job posting over HTTP (no browser; safe during a run)')
    p.add_argument('id'); p.add_argument('--url')
    p = sub.add_parser('reapply', help='queue the listing for one more try in the next run'); p.add_argument('id')
    p.add_argument('--note', default='')
    p = sub.add_parser('cancel-reapply'); p.add_argument('id')
    p = sub.add_parser('snapshot', help='save the job posting by hand (attempts the run did not save one for)')
    p.add_argument('id'); p.add_argument('--html-file'); p.add_argument('--url')
    p.add_argument('--tab', type=int); p.add_argument('--no-navigate', action='store_true')
    p = sub.add_parser('attach-resume'); p.add_argument('id'); p.add_argument('--file', required=True)
    sub.add_parser('sources', help='the job sources and whether each is on')
    p = sub.add_parser('source', help='turn a job source on or off for the next runs'); p.add_argument('id')
    p.add_argument('state', choices=('on', 'off'))
    sub.add_parser('import', help='bring older run log lines in as attempts (idempotent)')
    p = sub.add_parser('serve'); p.add_argument('--port', type=int, default=8765)
    p.add_argument('--host', default='127.0.0.1', help='0.0.0.0 to accept connections from the private network (public addresses are refused)')
    p.add_argument('--open', action='store_true', help='with --host 0.0.0.0: accept any client address, not only private ones (no login!)')
    p.add_argument('--allow-host', action='append', default=[], metavar='NAME',
                   help='also accept this DNS name in the Host header (repeatable; ".example.lan" = any name under it)')
    a = ap.parse_args()
    try:
        if a.cmd == 'rounds':
            r = store.rounds()
            out({'rounds': r[:a.last] if a.last else r, 'totals': store.totals()})
        elif a.cmd == 'list':
            out(store.attempts(a.run, a.q, a.status.replace('_', ' ') if a.status else None,
                               {'yes': True, 'no': False}.get(a.audited)))
        elif a.cmd == 'get':
            out(store.get(a.id, text=not a.no_text))
        elif a.cmd == 'set':
            if a.verdict is None and a.notes is None:
                raise store.Err('give --verdict and/or --notes')
            out(store.set_review(a.id, a.verdict, a.notes))
        elif a.cmd == 'audit':
            out(store.set_audit(a.id, not a.clear, a.by, a.note))
        elif a.cmd == 'applied-by-hand':
            out(store.mark_manual(a.id, a.url, a.company, a.role, a.location, a.note))
        elif a.cmd == 'fetch-posting':
            out(store.fetch_posting(a.id, a.url))
        elif a.cmd == 'reapply':
            out(store.request_reapply(a.id, a.note))
        elif a.cmd == 'cancel-reapply':
            out(store.cancel_reapply(a.id))
        elif a.cmd == 'snapshot':
            out(store.snapshot(a.id, a.html_file, a.tab, not a.no_navigate, a.url))
        elif a.cmd == 'attach-resume':
            out(store.attach_resume(a.id, a.file))
        elif a.cmd == 'sources':
            out(store.job_sources())
        elif a.cmd == 'source':
            out(store.set_job_source(a.id, a.state == 'on'))
        elif a.cmd == 'import':
            out({'created': store.refresh(force=True)})
        elif a.cmd == 'serve':
            import server
            server.serve(a.port, a.host, a.open, a.allow_host)
    except (store.Err, RuntimeError, OSError) as e:
        out({'error': str(e)})
        sys.exit(1)


if __name__ == '__main__':
    main()
