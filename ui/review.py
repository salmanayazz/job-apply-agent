#!/usr/bin/env python3
"""CLI for the application review UI. Prints JSON only; errors are {"error": ...} with exit code 1.
See ui/README.md.  Commands: list, get, set, snapshot, attach-resume, next-unreviewed, serve."""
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
    p = sub.add_parser('list'); p.add_argument('--verdict', choices=store.VERDICTS)
    p = sub.add_parser('get'); p.add_argument('id'); p.add_argument('--no-text', action='store_true')
    p = sub.add_parser('set'); p.add_argument('id'); p.add_argument('--verdict', choices=store.VERDICTS)
    p.add_argument('--notes')
    p = sub.add_parser('snapshot'); p.add_argument('id'); p.add_argument('--html-file')
    p.add_argument('--tab', type=int); p.add_argument('--no-navigate', action='store_true')
    p = sub.add_parser('attach-resume'); p.add_argument('id'); p.add_argument('--file')
    sub.add_parser('next-unreviewed')
    p = sub.add_parser('serve'); p.add_argument('--port', type=int, default=8765)
    a = ap.parse_args()
    try:
        if a.cmd == 'list':
            out([{k: m[k] for k in ('id', 'company', 'role', 'url', 'applied_at', 'verdict', 'has_page', 'has_resume')}
                 for m in store.list_apps(a.verdict)])
        elif a.cmd == 'get':
            out(store.get(a.id, text=not a.no_text))
        elif a.cmd == 'set':
            if a.verdict is None and a.notes is None:
                raise store.Err('give --verdict and/or --notes')
            out(store.set_review(a.id, a.verdict, a.notes))
        elif a.cmd == 'snapshot':
            out(store.snapshot(a.id, a.html_file, a.tab, not a.no_navigate))
        elif a.cmd == 'attach-resume':
            out(store.attach_resume(a.id, a.file))
        elif a.cmd == 'next-unreviewed':
            out(store.next_unreviewed())
        elif a.cmd == 'serve':
            import server
            server.serve(a.port)
    except (store.Err, RuntimeError, OSError) as e:
        out({'error': str(e)})
        sys.exit(1)


if __name__ == '__main__':
    main()
