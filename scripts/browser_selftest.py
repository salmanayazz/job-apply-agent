#!/usr/bin/env python3
"""Self test for the persistent browser connection (browser.py daemon): speed, a tab stuck loading does not
block other tabs, dialogs opened between commands, source changes, Chrome restarts, the direct fallback.
Own headless Chrome by default (see selftest_lib.py)."""
import http.server
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from selftest_lib import Harness, HERE  # noqa: E402

PAGE = '<!doctype html><title>MAIN</title><button onclick="document.title=\'HIT\'">Go</button>'


class Slow(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(60)
        try:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'<title>SLOW</title>')
        except Exception:
            pass

    def log_message(self, *a):
        pass


T = Harness()
slow = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Slow)
slow.daemon_threads = True
threading.Thread(target=slow.serve_forever, daemon=True).start()
SLOW_URL = 'http://127.0.0.1:%d/' % slow.server_address[1]
try:
    tab = T.open(PAGE)
    rc, o = tab.act('wait', '--seconds', '0')  # starts the daemon
    T.check('first command starts the daemon', rc == 0, o)
    t0 = time.time()
    for _ in range(5):
        tab.act('wait', '--seconds', '0')
    avg = (time.time() - t0) / 5
    T.check('a command through the daemon is fast (avg %.2f s)' % avg, avg < 0.6)

    # a tab stuck in a navigation that never commits must not block commands on another tab
    stuck = T.open(url=SLOW_URL, wait=1)
    t0 = time.time()
    rc, o = tab.act('click', '--text', 'Go')
    T.check('a tab stuck loading does not block a click on another tab (%.1f s)' % (time.time() - t0), rc == 0 and time.time() - t0 < 8 and tab.js('document.title') == 'HIT', o)
    rc, o = tab.act('tabs')
    T.check('tabs lists the stuck tab too', rc == 0 and stuck.id in o, o)
    rc, o = tab.act('close', '--tab', stuck.id)
    T.check('a stuck tab can be closed', rc == 0 and stuck.id not in tab.act('tabs')[1], o)

    # a dialog that opens while no command is running is answered at once and reported by the next command
    tab.act('wait', '--seconds', '0')
    tab.js("(setTimeout(() => { document.title = confirm('Leave this page?') ? 'LEFT' : 'STAYED'; }, 200), 1)")
    time.sleep(2.5)
    rc, o = tab.act('wait', '--seconds', '0')
    T.check('a dialog opened between commands is answered and reported', rc == 0 and 'DIALOG (opened between commands)' in o and 'LEFT' in o, o)

    # the daemon restarts itself when its code changes
    f = os.path.join(HERE, 'find.js')
    st = os.stat(f)
    os.utime(f, (st.st_atime, st.st_mtime + 1))
    try:
        rc, o = tab.act('click', '--text', 'Go')
        T.check('after a source change the next command still works (fresh daemon)', rc == 0, o)
    finally:
        os.utime(f, (st.st_atime, st.st_mtime))

    # Chrome restarts: the daemon reconnects
    T.restart_chrome()
    tab2 = T.open(PAGE)
    rc, o = tab2.act('click', '--text', 'Go')
    T.check('after Chrome restarts the daemon reconnects', rc == 0 and tab2.js('document.title') == 'HIT', o)

    # direct mode (no daemon)
    p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_act.py'), 'tabs'], capture_output=True, text=True,
                       env=dict(T.env, JOB_APPS_NO_DAEMON='1'), timeout=60)
    T.check('JOB_APPS_NO_DAEMON=1 connects directly', p.returncode == 0 and 'MAIN' in p.stdout + p.stderr, p.stdout + p.stderr)
    p = subprocess.run([sys.executable, os.path.join(HERE, 'browser.py'), 'status'], capture_output=True, text=True, env=T.env)
    T.check('browser.py status reports the daemon', 'running' in p.stdout, p.stdout)
finally:
    slow.shutdown()
    T.finish()
