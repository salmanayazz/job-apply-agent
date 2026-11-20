#!/usr/bin/env python3
"""Wall clock for the 10 minute per-listing budget. Subagents cannot feel time passing (one reported 68 minutes
for a listing that ran 10), so they read it here.

  budget.py start            start the clock for this listing (run it first, right after reading the rules)
  budget.py check [--limit 10]   print elapsed minutes and OK, WARN (80% used) or OVER; exit 0 OK/WARN, 4 OVER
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
        print('clock started')
        return
    limit = 10.0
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
