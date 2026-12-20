#!/usr/bin/env python3
"""Shared harness for the browser selftests.

By default every test runs against its OWN throwaway headless Firefox (a browser daemon instance of its own,
JOB_APPS_BROWSER=selftest-<pid>, with a temp profile and no window), so tests are safe while a run is using the
agent browser. Set SELFTEST_AGENT_BROWSER=1 to test in the agent browser instead (then do not run them during a
run). Metrics and answers go to temp files.

  T = Harness()                      # starts the test's browser (or uses the agent browser)
  tab = T.open(html=...) | T.open(url=...)
  rc, out = tab.act('click', '--text', 'Go')     # runs cdp_act.py against this tab (by tab id)
  out = tab.dom()                    # runs cdp_dom.py against this tab
  tab.js("document.title")           # evaluate in the tab (top frame), or tab.js(expr, frame_url_part='localhost')
  T.check('name', cond, detail); T.finish()      # closes its tabs (and its browser), prints SUMMARY, exits 0/1
"""
import http.server
import importlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)



def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    """Tiny HTTP server: routes = {'/path': html_bytes_or_str}; add more with .add() once .port is known.
    Reachable as 127.0.0.1 and localhost, which are two different sites (a localhost iframe is cross-origin)."""
    def __init__(self, routes=None):
        init, self.routes = routes or {}, {}
        routes = self.routes
        for k, v in init.items():
            self.add(k, v)

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = routes.get(self.path.split('?')[0])
                self.send_response(200 if body is not None else 404)
                body = body if body is not None else b'not found'
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(('0.0.0.0', 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def add(self, path, body):
        self.routes[path] = body.encode() if isinstance(body, str) else body

    def url(self, path, host='127.0.0.1'):
        return 'http://%s:%d%s' % (host, self.port, path)

    def stop(self):
        self.srv.shutdown()


class Tab:
    def __init__(self, harness, tid):
        self.h, self.id = harness, tid

    def act(self, *argv):
        p = subprocess.run([sys.executable, config.script('cdp_act.py'), argv[0], '--tab', self.id] + list(argv[1:]),
                           capture_output=True, text=True, env=self.h.env, timeout=120)
        return p.returncode, p.stdout + p.stderr

    def dom(self, *argv):
        p = subprocess.run([sys.executable, config.script('cdp_dom.py'), '--tab', self.id] + list(argv),
                           capture_output=True, text=True, env=self.h.env, timeout=120)
        return p.stdout + p.stderr

    def js(self, expr, frame_url_part=None):
        """Evaluate expr in this tab's top frame, or in the first frame whose URL contains frame_url_part.
        Runs through the browser daemon like the tools do (see run() below)."""
        return json.loads(_call('js', self.id, frame_url_part or '', expr))


def run(sess, argv):
    """Daemon entry for the harness. argv[0] = op:
      js TAB FRAME_URL_PART EXPR   print the value as JSON
      open URL | html HTML         open a tab (html: a blank tab with that content), print its id
      close TAB                    close a tab
      count                        print the number of tabs"""
    import browser
    op = argv[0]
    if op == 'js':
        tid, part, expr = argv[1:]
        _, page = sess.pick(tid)
        fr = page.main_frame
        if part:
            fr = next(f for f in page.frames if part in f.url and f is not page.main_frame)
        print(json.dumps(browser.expr(fr, expr)))
    elif op == 'open':
        print(sess.tab_id(sess.new_tab(argv[1], wait='load')))
    elif op == 'html':
        p = sess.new_tab('about:blank', wait='load')
        p.set_content(argv[1], wait_until='load')
        print(sess.tab_id(p))
    elif op == 'close':
        try:
            sess.close_tab(sess.pick(argv[1])[1])
        except RuntimeError:
            pass
    elif op == 'count':
        print(len(sess.pages()))
    return 0


def _call(*argv):
    import browser
    code, out = browser.dispatch('selftest_lib', list(argv))
    if code != 0:
        raise RuntimeError('selftest_lib %s failed: %s' % (argv[0], out[-400:]))
    return out.strip().splitlines()[-1] if out.strip() else ''


class Harness:
    def __init__(self):
        self.results = []
        self.tabs = []
        self.tmp = tempfile.mkdtemp(prefix='selftest_')
        self.env = dict(os.environ)
        self.env.setdefault('JOB_APPS_EVENTS', os.path.join(self.tmp, 'events.jsonl'))
        os.environ['JOB_APPS_EVENTS'] = self.env['JOB_APPS_EVENTS']
        for k, v in (('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_LISTING', 'current_listing.json'),
                     ('JOB_APPS_RECORDS', 'applications')):  # never the real answers files
            self.env.setdefault(k, os.path.join(self.tmp, v))
            os.environ[k] = self.env[k]
        self.own = os.environ.get('SELFTEST_AGENT_BROWSER') != '1'
        if self.own:
            for k, v in (('JOB_APPS_BROWSER', 'selftest-%d' % os.getpid()), ('JOB_APPS_PROFILE', os.path.join(self.tmp, 'profile')),
                         ('JOB_APPS_HEADLESS', '1'), ('JOB_APPS_ALLOW_LOCAL', '1'), ('JOB_APPS_HUMANIZE', os.environ.get('SELFTEST_HUMANIZE', '0'))):  # SELFTEST_HUMANIZE=1.5 walks the pointer, to look at motion
                self.env[k] = v
                os.environ[k] = v
        import browser
        importlib.reload(browser)  # it read the instance settings at import
        browser.dispatch('cdp_act', ['tabs'])  # start this test's daemon and browser
        self.before = self.page_count()

    def restart_browser(self):
        """Kill this test's Firefox (not the daemon); the next command starts a new one. Tabs are gone."""
        import browser
        for pid in browser._profile_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(3)
        self.tabs = []

    def page_count(self):
        return int(_call('count'))

    def open(self, html=None, url=None, wait=0.5):
        tid = _call('html', html) if url is None else _call('open', url)
        self.tabs.append(tid)
        time.sleep(wait)
        return Tab(self, tid)

    def check(self, name, ok, detail=''):
        self.results.append(bool(ok))
        print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)[-400:]))

    def finish(self):
        """Call from `finally:`. An exception that is still propagating is printed and counted as a failure
        (sys.exit below would otherwise hide it)."""
        exc = sys.exc_info()
        if exc[0] is not None and not issubclass(exc[0], SystemExit):
            import traceback
            traceback.print_exception(*exc)
            self.check('test script ran to the end (exception: %s)' % exc[1], False)
        import browser
        if self.own:
            browser.stop_daemon()  # this test's daemon, and with it its Firefox
            try:
                os.unlink(browser._paths()[2])  # its log
            except OSError:
                pass
        else:
            for tid in self.tabs:
                try:
                    _call('close', tid)
                except Exception:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)
        n = len(self.results)
        print('\nSUMMARY: %d passed, %d failed' % (sum(self.results), n - sum(self.results)))
        sys.exit(0 if all(self.results) else 1)
