#!/usr/bin/env python3
"""Wall clock for the 15 minute per-listing budget. Subagents cannot feel time passing (one reported 68 minutes
for a listing that ran 10), so they read it here.

  budget.py start --listing URL --name "Company - role" --run-log FILE [--country CANADA|US] [--location L]
                             start the clock for this listing (run it first, right after reading the rules); --listing and
                             --name also start the listing's answers file (answers.py) and its attempt folder (attempt.py,
                             filed under the run log's round), where the answers, posting, resume and outcome are kept for review
  budget.py check [--limit 15]   print elapsed minutes and OK, WARN (80% used) or OVER; exit 0 OK/WARN, 4 OVER
Run `check` after every page and before every retry. On OVER stop and record FAILED (budget) with diagnose.py.
"""
import os
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

F = os.path.join(config.SCRATCH, 'listing_clock')


def opt(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv[:-1] else ''


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'start':
        os.makedirs(os.path.dirname(F), exist_ok=True)
        open(F, 'w').write(str(time.time()))
        if '--listing' in sys.argv:
            import answers
            name = sys.argv[sys.argv.index('--name') + 1] if '--name' in sys.argv else ''
            c = answers.set_current(sys.argv[sys.argv.index('--listing') + 1], name)
            import attempt
            aid = attempt.start(c, opt('--run-log'), opt('--country'), opt('--location'))
            print('clock started; answers for this listing are kept in %s; attempt %s' % (answers.DIR, aid or 'NOT created'))
            if not opt('--run-log'):
                print('note: give --run-log <run log file from your task context> so this attempt is filed under its run')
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
