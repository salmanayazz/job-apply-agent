#!/usr/bin/env python3
"""Wall clock for the 15 minute per-listing budget. Subagents cannot feel time passing (one reported 68 minutes
for a listing that ran 10), so they read it here.

  budget.py start --listing URL --name "Company - role"
                             start the clock for this listing (run it first, right after reading the rules); --listing and
                             --name also start the listing's answers file (answers.py), where every answer is kept for review
  budget.py check [--limit 15]   print elapsed minutes and OK, WARN (80% used) or OVER; exit 0 OK/WARN, 4 OVER
Run `check` after every page and before every retry. On OVER stop and record FAILED (budget) with diagnose.py.
"""
import os
import sys
import time

F = os.path.expanduser('~/scratch/listing_clock')


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'start':
        os.makedirs(os.path.dirname(F), exist_ok=True)
        open(F, 'w').write(str(time.time()))
        if '--listing' in sys.argv:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import answers
            name = sys.argv[sys.argv.index('--name') + 1] if '--name' in sys.argv else ''
            answers.set_current(sys.argv[sys.argv.index('--listing') + 1], name)
            print('clock started; answers for this listing are kept in %s' % answers.DIR)
            return
        print('clock started (give --listing URL --name "Company - role" so the answers are kept for review)')
        return
    limit = 15.0
    if '--limit' in sys.argv:
        limit = float(sys.argv[sys.argv.index('--limit') + 1])
    try:
        el = (time.time() - float(open(F).read())) / 60
    except Exception:
        print('NO CLOCK: run budget.py start first')
        sys.exit(2)
    state = 'OVER' if el >= limit else 'WARN' if el >= limit * 0.8 else 'OK'
    print('%.1f of %g minutes used: %s' % (el, limit, state))
    sys.exit(4 if state == 'OVER' else 0)


if __name__ == '__main__':
    main()
