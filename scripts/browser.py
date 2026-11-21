#!/usr/bin/env python3
"""The one place that talks to the agent Chrome: Playwright attached over CDP to the Chrome that
start_agent_chrome.sh runs (127.0.0.1:9222; CDP_PORT overrides it, which the selftests use for a
throwaway headless Chrome). Playwright only ever disconnects: it never closes Chrome or other tabs.

Persistent connection. Attaching to Chrome waits on every tab, so a tab stuck in a slow navigation or showing
a dialog would stall a fresh connection. The browser commands (cdp_act.py, cdp_dom.py, simplify_autofill.py)
therefore run inside one long-lived process per Chrome port ("the daemon", `browser.py serve`), which stays
attached, answers dialogs as they appear, and runs one command at a time. The command scripts start it on
first use; it exits after IDLE_S without requests, when one of its source files changes (the next command
starts a fresh one), or with `browser.py stop`. It reconnects if Chrome restarts. If it cannot be started,
commands connect directly instead (JOB_APPS_NO_DAEMON=1 forces that).

Setup (once): see AGENTS.md (uv venv job-apps/.venv + playwright). Plain `python3 script.py` works:
this module adds the venv's site-packages to sys.path when playwright is not importable otherwise.

  browser.py serve | stop | status
"""
import contextlib
import importlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def _bootstrap():
    try:
        import playwright  # noqa: F401
        return
    except ImportError:
        pass
    ver = 'python%d.%d' % sys.version_info[:2]
    for root in (os.path.dirname(HERE), os.path.expanduser('~/job-apps')):
        sp = os.path.join(root, '.venv', 'lib', ver, 'site-packages')
        if os.path.isdir(sp):
            sys.path.insert(0, sp)
            return


_bootstrap()
try:
    from playwright.sync_api import sync_playwright, Error as PWError, TimeoutError as PWTimeout  # noqa: E402,F401 (PWError is re-exported)
except ImportError:
    sys.exit('ERROR: playwright is not installed. Run: ~/.local/bin/uv venv ~/job-apps/.venv --python /usr/bin/python3 '
             '&& ~/.local/bin/uv pip install --python ~/job-apps/.venv/bin/python -r ~/job-apps/requirements.txt')

PORT = int(os.environ.get('CDP_PORT', '9222'))
RUN_DIR = os.path.expanduser('~/.cache/job-apps')
IDLE_S = 3 * 3600
SOURCES = ('browser.py', 'cdp_act.py', 'cdp_dom.py', 'simplify_autofill.py', 'find.js', 'dom.js', 'creds.py', 'metrics.py', 'answers.py')


def http(path, method='GET'):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (PORT, path), method=method)
    return urllib.request.urlopen(req, timeout=10).read().decode('utf-8', 'replace')


def targets():
    """Page targets as Chrome lists them (/json/list order); this order defines tab indexes."""
    return [t for t in json.loads(http('/json/list')) if t.get('type') == 'page']


def new_tab(url):
    """Open url in a new tab of the current window (never a new window). Returns the target dict."""
    return json.loads(http('/json/new?' + url, 'PUT'))


def short(e):
    """First line of a Playwright error, without its call log."""
    s = str(e).strip()
    return s.split('\n')[0][:300] if s else e.__class__.__name__


def host_of(url):
    return url.split('/')[2].split(':')[0] if '//' in (url or '') else ''


class Session:
    def __init__(self, connect_timeout=15000):
        self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.connect_over_cdp('http://127.0.0.1:%d' % PORT, timeout=connect_timeout)
        except PWTimeout:
            self.pw.stop()
            # Attaching waits on every tab: one still committing a navigation, or showing a browser dialog, stalls it.
            raise RuntimeError('Chrome did not answer within %d s. A tab is probably stuck loading or showing a browser '
                               'dialog (alert, confirm or leave-page). Wait and retry; `cdp_act.py tabs` and `close --tab N` '
                               'still work; a dialog can be answered over VNC. Open tabs: %s'
                               % (connect_timeout // 1000, '; '.join('%s (%s)' % (t['title'][:40], host_of(t['url'])) for t in targets())))
        except Exception:
            self.pw.stop()
            raise
        self.in_command = False
        self.pending = []   # dialogs answered while no command was running
        self.ids = {}       # Page -> target id
        self._cdp = None
        for ctx in self.browser.contexts:
            # context-level, so a dialog that a new tab opens before Playwright reports the tab is not missed
            # (with no listener Playwright would dismiss it silently)
            ctx.on('dialog', self._dialog)

    def _dialog(self, d):
        # Without a handler Playwright would dismiss every dialog silently. Accept alert/confirm/beforeunload
        # (what a person clicking on would do next), dismiss prompts, and say so in the tool output.
        try:
            if d.type == 'prompt':
                d.dismiss()
                how = 'dismissed'
            else:
                d.accept()
                how = 'accepted'
        except Exception:
            how = 'could not be handled'
        msg = 'browser %s dialog %r %s' % (d.type, (d.message or '')[:150], how)
        if self.in_command:
            print('DIALOG: ' + msg)
        else:
            self.pending.append(msg)

    def begin(self):
        self.in_command = True
        for m in self.pending:
            print('DIALOG (opened between commands): ' + m)
        self.pending = []

    def end(self):
        self.in_command = False

    def alive(self):
        try:
            return self.browser.is_connected()
        except Exception:
            return False

    def pump(self, ms=100):
        """Let Playwright run for ms while no command runs. It must keep running: it holds every new tab paused
        until it has set the tab up, and it answers dialogs, both only while its event loop turns."""
        for p in self.pages()[:1]:
            try:
                p.wait_for_timeout(ms)
                return
            except Exception:
                pass
        try:  # no tab to wait on: a browser-level round trip also turns the loop
            if self._cdp is None:
                self._cdp = self.browser.new_browser_cdp_session()
            self._cdp.send('Browser.getVersion')
        except Exception:
            self._cdp = None
        time.sleep(ms / 1000.0)

    def pages(self):
        return [p for c in self.browser.contexts for p in c.pages]

    def target_id(self, p):
        tid = self.ids.get(p)
        if tid is None:
            s = p.context.new_cdp_session(p)
            try:
                tid = s.send('Target.getTargetInfo')['targetInfo']['targetId']
            finally:
                s.detach()
            self.ids[p] = tid
        return tid

    def tabs(self):
        """[(target dict, Page or None)] in /json/list order. None = Playwright has not attached it yet (still loading)."""
        by_id = {}
        for p in self.pages():
            try:
                by_id[self.target_id(p)] = p
            except Exception:
                pass
        return [(t, by_id.get(t['id'])) for t in targets()]

    def pick(self, tab=None):
        """(target, page): --tab N (index from `tabs`) or a tab id; default the visible tab."""
        end = time.time() + 10
        while True:
            ts = self.tabs()
            if not ts:
                raise RuntimeError('no tabs open')
            if tab is None or str(tab) == '':
                live = [(t, p) for t, p in ts if p is not None]
                for t, p in live:
                    try:
                        if p.evaluate('document.visibilityState') == 'visible':
                            return t, p
                    except Exception:
                        continue
                if live:
                    return live[0]
                hit = None
            else:
                s = str(tab)
                if s.isdigit():
                    if int(s) >= len(ts):
                        raise RuntimeError('no tab %s (there are %d)' % (s, len(ts)))
                    hit = ts[int(s)]
                else:
                    hit = next((x for x in ts if x[0]['id'] == s), None)
                    if hit is None:
                        raise RuntimeError('no tab with id %s' % s)
                if hit[1] is not None:
                    return hit
            if time.time() > end:
                raise RuntimeError('the tab is still loading and cannot be used yet (%s); wait and retry' % ((hit or ts[0])[0]['url'][:100]))
            self.pump(300)

    def close(self):
        try:
            self.pw.stop()  # disconnect only; Chrome and its tabs stay
        except Exception:
            pass


def main_for(script):
    """`if __name__ == '__main__': browser.main_for('cdp_act')` in a command script."""
    code, out = dispatch(script, sys.argv[1:])
    sys.stdout.write(out)
    sys.exit(code)


@contextlib.contextmanager
def session():
    """A direct, short-lived connection (ui/, discord_parse.py, selftests). Commands use the daemon instead."""
    s = Session()
    s.begin()
    try:
        yield s
    finally:
        s.close()


def cdp(page):
    """Raw CDP session for the page target (closed-shadow DOM pierce, MHTML snapshots)."""
    return page.context.new_cdp_session(page)


def expr(target, js):
    """Evaluate a JS expression (not a function) in a page or frame and return its value."""
    return target.evaluate('() => (%s)' % js)


def state_line(page):
    try:
        s = page.evaluate('() => ({u: location.href, t: document.title, y: Math.round(scrollY),'
                          ' h: document.documentElement.scrollHeight, v: innerHeight, r: document.readyState})')
        bottom = s['y'] + s['v'] >= s['h'] - 2
        return '-> %s | %s | scrollY=%d/%d at_bottom=%s ready=%s tabs=%d' % (
            s['u'][:150], s['t'][:70], s['y'], s['h'], bottom, s['r'], len(targets()))
    except Exception as e:
        return '-> (state unavailable: %s)' % short(e)


# ---------------------------------------------------------------- daemon

def _paths():
    base = os.path.join(RUN_DIR, 'browser-%d' % PORT)
    return base + '.sock', base + '.pid', base + '.log'


def _stamp():
    return tuple(os.path.getmtime(os.path.join(HERE, f)) for f in SOURCES if os.path.exists(os.path.join(HERE, f)))


def _run_script(sess, script, argv):
    """Run script.run(sess, argv) capturing its output. Returns (exit code, output)."""
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        sess.begin()
        try:
            mod = importlib.import_module(script)
            code = mod.run(sess, argv) or 0
        except SystemExit as e:
            if isinstance(e.code, int) or e.code is None:
                code = e.code or 0
            else:
                print(e.code)
                code = 1
        except Exception as e:
            print('ERROR: %s' % short(e))
            code = 1
        finally:
            sess.end()
    return code, buf.getvalue()


def serve():
    sock_path, pid_path, _ = _paths()
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    if os.path.exists(sock_path):
        try:
            c = socket.socket(socket.AF_UNIX)
            c.connect(sock_path)
            c.close()
            print('another daemon is already serving %s' % sock_path)
            return
        except OSError:
            os.unlink(sock_path)
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock_path)
    os.chmod(sock_path, 0o600)
    srv.listen(16)
    srv.setblocking(False)
    with open(pid_path, 'w') as f:
        f.write(str(os.getpid()))
    stamp = _stamp()
    sys.path.insert(0, HERE)
    sess, last, checked = None, time.time(), 0.0
    print('%s serving CDP port %d on %s' % (time.strftime('%H:%M:%S'), PORT, sock_path), flush=True)
    try:
        while time.time() - last < IDLE_S:
            try:
                conn, _ = srv.accept()
            except BlockingIOError:
                if sess is None:
                    time.sleep(0.2)
                    continue
                if time.time() - checked > 2:
                    checked = time.time()
                    if not sess.alive():
                        sess.close()
                        sess = None
                        continue
                sess.pump()
                continue
            last = time.time()
            with conn:
                conn.setblocking(True)
                conn.settimeout(10)
                try:
                    req = json.loads(_recv_line(conn))
                except Exception:
                    continue
                if req.get('op') == 'stop':
                    _send(conn, {'stopped': True})
                    return
                if _stamp() != stamp:
                    _send(conn, {'restart': True})
                    print('%s sources changed; exiting so the next command starts fresh' % time.strftime('%H:%M:%S'), flush=True)
                    return
                if sess is None or not sess.alive():
                    if sess is not None:
                        sess.close()
                    try:
                        sess = Session()
                    except Exception as e:
                        sess = None
                        _send(conn, {'code': 1, 'out': 'ERROR: %s\n' % short(e)})
                        continue
                code, out = _run_script(sess, req['script'], req['argv'])
                try:
                    _send(conn, {'code': code, 'out': out})
                except OSError:
                    pass
                print('%s %s %s -> %d' % (time.strftime('%H:%M:%S'), req['script'], (req['argv'] or [''])[0], code), flush=True)
    finally:
        if sess is not None:
            sess.close()
        for p in (sock_path, pid_path):
            try:
                os.unlink(p)
            except OSError:
                pass


def _send(conn, obj):
    conn.sendall((json.dumps(obj) + '\n').encode())


def _recv_line(conn):
    buf = b''
    while not buf.endswith(b'\n'):
        chunk = conn.recv(1 << 16)
        if not chunk:
            break
        buf += chunk
    return buf.decode('utf-8', 'replace')


class Unavailable(Exception):
    pass


def _start_daemon():
    sock_path, pid_path, log_path = _paths()
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    log = open(log_path, 'a')
    subprocess.Popen([sys.executable, os.path.join(HERE, 'browser.py'), 'serve'], stdin=subprocess.DEVNULL,
                     stdout=log, stderr=log, start_new_session=True, cwd=HERE)
    end = time.time() + 20
    while time.time() < end:
        if os.path.exists(sock_path):
            return
        time.sleep(0.1)
    raise Unavailable('daemon did not start; see %s' % log_path)


def _request(req, timeout):
    sock_path = _paths()[0]
    c = socket.socket(socket.AF_UNIX)
    c.settimeout(timeout)
    try:
        c.connect(sock_path)
    except OSError:
        c.close()
        raise FileNotFoundError
    try:
        _send(c, req)
        line = _recv_line(c)
    finally:
        c.close()
    if not line:
        raise Unavailable('daemon closed the connection')
    return json.loads(line)


def stop_daemon():
    sock_path, pid_path, _ = _paths()
    try:
        _request({'op': 'stop'}, 30)
        return True
    except Exception:
        pass
    kill_daemon()
    return False


def kill_daemon():
    sock_path, pid_path, _ = _paths()
    try:
        os.kill(int(open(pid_path).read().strip()), signal.SIGKILL)
    except Exception:
        pass
    for p in (sock_path, pid_path):
        try:
            os.unlink(p)
        except OSError:
            pass


def _timeout_for(argv):
    """Generous ceiling for one command: 120 s plus any wait the command was asked to do."""
    t = 120.0
    for i, a in enumerate(argv[:-1]):
        if a in ('--timeout', '--seconds', '--wait', '--done-timeout'):
            try:
                t += float(argv[i + 1])
            except ValueError:
                pass
    return t


def dispatch(script, argv):
    """Entry point of the command scripts: run `script.run(sess, argv)` in the daemon (or directly).
    Returns (exit code, output). Notes about the daemon itself are printed straight away."""
    if os.environ.get('JOB_APPS_NO_DAEMON') != '1':
        timeout = _timeout_for(argv)
        for attempt in range(3):
            try:
                resp = _request({'script': script, 'argv': argv}, timeout)
            except FileNotFoundError:
                try:
                    _start_daemon()
                except Unavailable as e:
                    print('note: %s; connecting directly' % e)
                    break
                continue
            except socket.timeout:
                kill_daemon()
                return 1, 'ERROR: the command did not finish within %d s; the browser daemon was restarted. Retry the command.\n' % timeout
            except (Unavailable, OSError, ValueError) as e:
                kill_daemon()
                print('note: browser daemon problem (%s); retrying' % e)
                continue
            if resp.get('restart'):
                time.sleep(0.3)
                continue
            return resp['code'], resp['out']
    # direct connection (no daemon)
    sys.path.insert(0, HERE)
    try:
        sess = Session()
    except Exception as e:
        return 1, 'ERROR: %s\n' % short(e)
    try:
        return _run_script(sess, script, argv)
    finally:
        sess.close()


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'serve':
        serve()
    elif cmd == 'stop':
        print('stopped' if stop_daemon() else 'no daemon answered; killed any leftover')
    elif cmd == 'status':
        sp, pp, lp = _paths()
        print('daemon for port %d: %s (log %s)' % (PORT, 'running' if os.path.exists(sp) else 'not running', lp))
    else:
        print(__doc__)
