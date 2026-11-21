#!/usr/bin/env python3
"""Shared harness for the browser selftests.

By default every test runs against its OWN throwaway headless Chrome on a free port (CDP_PORT is set for the
child processes, which also gives the test its own browser daemon), so tests are safe while a run is using the
agent Chrome. Set SELFTEST_AGENT_CHROME=1 to test
against the agent Chrome on 9222 instead (then do not run them during a run). Metrics go to a temp file.

  T = Harness()                      # starts Chrome (or attaches to 9222)
  tab = T.open(html=...) | T.open(url=...)
  rc, out = tab.act('click', '--text', 'Go')     # runs cdp_act.py against this tab (by tab id)
  out = tab.dom()                    # runs cdp_dom.py against this tab
  tab.js("document.title")           # evaluate in the tab (top frame), or tab.js(expr, frame_url_part='localhost')
  T.check('name', cond, detail); T.finish()      # closes its tabs (and its Chrome), prints SUMMARY, exits 0/1
"""
import http.server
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
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _get(port, path, method='GET'):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path), method=method)
    return urllib.request.urlopen(req, timeout=10).read().decode('utf-8', 'replace')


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
        p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_act.py'), argv[0], '--tab', self.id] + list(argv[1:]),
                           capture_output=True, text=True, env=self.h.env, timeout=120)
        return p.returncode, p.stdout + p.stderr

    def dom(self, *argv):
        p = subprocess.run([sys.executable, os.path.join(HERE, 'cdp_dom.py'), '--tab', self.id] + list(argv),
                           capture_output=True, text=True, env=self.h.env, timeout=120)
        return p.stdout + p.stderr

    def js(self, expr, frame_url_part=None):
        """Evaluate expr in this tab's top frame, or in the first frame whose URL contains frame_url_part.
        Runs through the browser daemon like the tools do (see run() below)."""
        import browser
        code, out = browser.dispatch('selftest_lib', [self.id, frame_url_part or '', expr])
        if code != 0:
            raise RuntimeError('js failed: ' + out[-300:])
        return json.loads(out.strip().splitlines()[-1])


def run(sess, argv):
    """Daemon entry for Tab.js: argv = [tab id, frame url part or '', expression]. Prints the value as JSON."""
    import browser
    tid, part, expr = argv
    _, page = sess.pick(tid)
    fr = page.main_frame
    if part:
        fr = next(f for f in page.frames if part in f.url and f is not page.main_frame)
    print(json.dumps(browser.expr(fr, expr)))
    return 0


class Harness:
    def __init__(self):
        self.results = []
        self.tabs = []
        self.tmp = tempfile.mkdtemp(prefix='selftest_')
        self.env = dict(os.environ)
        self.env.setdefault('JOB_APPS_EVENTS', os.path.join(self.tmp, 'events.jsonl'))
        os.environ['JOB_APPS_EVENTS'] = self.env['JOB_APPS_EVENTS']
        for k, v in (('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_LISTING', 'current_listing.json')):  # never the real answers files
            self.env.setdefault(k, os.path.join(self.tmp, v))
            os.environ[k] = self.env[k]
        self.chrome = None
        if os.environ.get('SELFTEST_AGENT_CHROME') == '1':
            self.port = 9222
        else:
            self.port = free_port()
            self.launch_chrome()
        self.env['CDP_PORT'] = str(self.port)
        os.environ['CDP_PORT'] = str(self.port)
        import browser
        browser.dispatch('cdp_act', ['tabs'])  # start this test's daemon while its Chrome is idle (attaching waits on loading tabs)
        self.before = self.page_count()

    def launch_chrome(self):
        self.chrome = subprocess.Popen(
            ['google-chrome', '--headless=new', '--remote-debugging-port=%d' % self.port,
             '--user-data-dir=' + os.path.join(self.tmp, 'profile'), '--no-first-run', '--no-default-browser-check',
             # a fresh profile otherwise waits ~10-25 s on the desktop keyring (cookie encryption) and proxy
             # settings before its first http load
             '--password-store=basic', '--no-proxy-server', '--window-size=1280,800', 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(80):
            try:
                _get(self.port, '/json/version')
                return
            except Exception:
                time.sleep(0.25)
        raise RuntimeError('throwaway Chrome did not start')

    def kill_chrome(self):
        # google-chrome is a wrapper script: signal the whole process group, or the real browser is orphaned
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.chrome.pid, sig)
                self.chrome.wait(10)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
        # Chrome can leave the wrapper's process group: also kill anything still using this test's profile
        prof = os.path.join(self.tmp, 'profile')
        for pid in os.listdir('/proc'):
            if pid.isdigit():
                try:
                    if prof.encode() in open('/proc/%s/cmdline' % pid, 'rb').read():
                        os.kill(int(pid), signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    pass

    def restart_chrome(self):
        """Kill the throwaway Chrome and start a new one on the same port and profile (tabs are gone)."""
        self.kill_chrome()
        time.sleep(1)
        self.tabs = []
        self.launch_chrome()

    def page_count(self):
        return len([t for t in json.loads(_get(self.port, '/json/list')) if t.get('type') == 'page'])

    def open(self, html=None, url=None, wait=1.5):
        url = url or ('data:text/html;charset=utf-8,' + urllib.parse.quote(html))
        t = json.loads(_get(self.port, '/json/new?' + url, 'PUT'))
        self.tabs.append(t['id'])
        time.sleep(wait)
        return Tab(self, t['id'])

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
        for tid in self.tabs:
            try:
                _get(self.port, '/json/close/' + tid)
            except Exception:
                pass
        if self.chrome:
            import browser
            browser.stop_daemon()  # the daemon this test's commands started for its own Chrome port
            try:
                os.unlink(browser._paths()[2])  # its log
            except OSError:
                pass
            self.kill_chrome()
        shutil.rmtree(self.tmp, ignore_errors=True)
        n = len(self.results)
        print('\nSUMMARY: %d passed, %d failed' % (sum(self.results), n - sum(self.results)))
        sys.exit(0 if all(self.results) else 1)
