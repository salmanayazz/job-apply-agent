#!/usr/bin/env python3
"""Self test for the browser daemon (browser.py): speed, a tab stuck loading does not block other tabs, dialogs
opened between commands, a tab a page opens becomes the active tab, source changes reload without losing tabs,
Firefox restarts. Own headless Firefox by default (see selftest_lib.py)."""
import http.server
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from selftest_lib import Harness  # noqa: E402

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
    time.sleep(15)  # a freshly started Firefox keeps a one-CPU VM busy for ~15 s; measure the steady state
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

    # a tab the page opens becomes the active tab; closing it makes the previous one active again
    tab.js("(document.body.insertAdjacentHTML('beforeend', '<a id=pop target=_blank href=\\'about:blank#popup\\'>Pop</a>'), 1)")
    n0 = T.page_count()
    rc, o = tab.act('click', '--sel', '#pop')
    time.sleep(1)
    rc, o = tab.act('tabs')
    active = [l for l in o.splitlines() if '| active |' in l]
    T.check('a tab opened by the page becomes the active tab', T.page_count() == n0 + 1 and active and '#popup' in active[0], o)
    pid = active[0].split('|')[1].strip() if active else ''
    T.tabs.append(pid)
    rc, o = tab.act('close', '--tab', pid)
    rc, o = tab.act('tabs')
    T.check('closing the active tab makes the last remaining tab active', rc == 0 and len([l for l in o.splitlines() if '| active |' in l]) == 1 and pid not in o, o)

    # a page with a leave-page handler still closes (no dialog blocks it), and closing every tab leaves one blank tab
    n0 = T.page_count()
    u = T.open('<title>UNLOAD</title><script>addEventListener("beforeunload", e => { e.preventDefault(); e.returnValue = "x"; })</script><input id=i>')
    u.act('type', '--sel', '#i', '--value', 'dirty')  # user activation arms beforeunload
    rc, o = u.act('close', '--tab', u.id)
    T.check('a page with a leave-page handler closes', rc == 0 and T.page_count() == n0, o)

    # a code change is reloaded in the daemon: the browser and its tabs stay
    f = config.script('find.js')
    st = os.stat(f)
    os.utime(f, (st.st_atime, st.st_mtime + 1))
    try:
        n0 = T.page_count()
        rc, o = tab.act('click', '--text', 'Go')
        T.check('after a source change the next command works and no tab was lost', rc == 0 and T.page_count() == n0, o)
    finally:
        os.utime(f, (st.st_atime, st.st_mtime))

    # Firefox dies: the next command starts it again and says so
    T.restart_browser()
    tab2 = T.open(PAGE)
    rc, o = tab2.act('click', '--text', 'Go')
    T.check('after Firefox dies the next command starts it again', rc == 0 and tab2.js('document.title') == 'HIT', o)

    rc, o = tab2.act('tabs')
    for line in o.splitlines():
        if '|' in line:
            tab2.act('close', '--tab', line.split('|')[1].strip())
    rc, o = tab2.act('tabs')
    T.check('closing every tab leaves one blank tab and the browser up', rc == 0 and len([l for l in o.splitlines() if '|' in l]) == 1, o)

    p = subprocess.run([sys.executable, config.script('browser.py'), 'status'], capture_output=True, text=True, env=T.env)
    T.check('browser.py status reports the daemon and Firefox', 'Firefox running' in p.stdout, p.stdout)

    # a socket file that exists but does not accept connections yet (bound, not listening) is not a daemon
    import socket
    import tempfile
    import browser
    sp = os.path.join(tempfile.mkdtemp(prefix='sock_'), 's.sock')
    s = socket.socket(socket.AF_UNIX)
    s.bind(sp)
    before = browser._answers(sp)
    s.listen(1)
    T.check('a daemon counts as up only once it accepts connections, not when its socket file appears',
            os.path.exists(sp) and before is False and browser._answers(sp) is True, before)
    s.close()

    # a daemon over its memory limit restarts itself once idle (same pid, same socket) and the next command says so
    if T.own:
        browser.stop_daemon()
        env = dict(T.env, JOB_APPS_DAEMON_MAX_RSS_MB='1', JOB_APPS_DAEMON_IDLE_S='2')  # idle 2 s, no restart for 10 s

        def tabs_cmd():
            q = subprocess.run([sys.executable, config.script('cdp_act.py'), 'tabs'], capture_output=True, text=True, env=env, timeout=120)
            return q.returncode, q.stdout + q.stderr
        rc1, o1 = tabs_cmd()  # starts the daemon
        pid1 = open(browser._paths()[1]).read()
        time.sleep(16)  # quiet long enough for the restart
        rc, o2 = tabs_cmd()
        pid2 = open(browser._paths()[1]).read()
        T.check('a daemon over its memory limit restarts itself when idle and the next command says so',
                rc1 == 0 and rc == 0 and 'restarted itself' in o2 and 'restarted itself' not in o1 and pid1 == pid2, o1 + o2)
finally:
    slow.shutdown()
    T.finish()
