#!/usr/bin/env python3
"""The one place that talks to the agent browser: a patched Firefox driven by invisible_playwright
(https://github.com/oss-invisible/playwright; Playwright's API, Firefox engine with an in-engine fingerprint).

The browser lives inside the daemon. invisible_playwright drives Firefox over a pipe owned by the process that
launched it, so nothing can attach to a running Firefox from outside. One long-lived process per browser
instance ("the daemon", `browser.py serve`) therefore launches Firefox on the agent's VNC display with the
persistent profile (PROFILE: sign-ins, cookies, the Simplify add-on), keeps it, answers dialogs as they appear,
and runs one command at a time for the command scripts (cdp_act.py, cdp_dom.py, simplify_autofill.py,
page_capture.py). The first command starts it; it runs until `browser.py stop`.
If Firefox dies or its window is closed, the next command starts it again (tabs from before are gone, the
profile and its sign-ins stay).

Code edits: when a command script or a module it imports changes, the daemon reloads it before the next
command, so Firefox and its tabs survive. A change to browser.py itself needs `browser.py restart`, which
restarts Firefox (the next command says so).

Tabs: the daemon gives every tab an id (t1, t2, ...) that stays fixed while the daemon runs; the index is the
tab's place in `cdp_act.py tabs`. Firefox under automation reports every tab as visible, so the daemon keeps
track of the ACTIVE tab instead: the newest tab (including one a page opened), or the one last activated. It is
what a command acts on when no --tab is given.

Environment (or .env, see config.py): JOB_APPS_BROWSER (instance name, default agent), JOB_APPS_PROFILE (default ~/firefox-agent),
JOB_APPS_DISPLAY (default :2), JOB_APPS_SCREEN (default 1280x800, the VNC desktop), JOB_APPS_HEADLESS=1 (no
window at all; the selftests), JOB_APPS_HUMANIZE (seconds a pointer movement may take, default 1.5; 0 = jump),
JOB_APPS_DAEMON_MAX_RSS_MB (default 1500; 0 = off). The daemon restarts itself (and Firefox) between commands
when its memory passes that limit, and the next command says so.

Pages never reach this machine or the private network: requests to localhost, private and link-local addresses are
refused (PRIVATE_URL; JOB_APPS_ALLOW_LOCAL=1 turns that off, which the selftests' own browsers do).

Setup (once): see README.md (uv venv job-apps/.venv + invisible-playwright), then `browser.py setup`, which
downloads the Firefox engine and puts the Simplify add-on into the profile. Plain `python3 script.py` works:
this module adds the venv's site-packages to sys.path when invisible_playwright is not importable otherwise.

  browser.py setup | serve | stop | restart | status
"""
import asyncio
import contextlib
import hashlib
import importlib
import io
import json
import os
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

HERE = os.path.dirname(os.path.abspath(__file__))


def _bootstrap():
    try:
        import invisible_playwright  # noqa: F401
        return
    except ImportError:
        pass
    config.use_venv(front=True)


_bootstrap()


def __getattr__(name):
    """browser.PWError / browser.PWTimeout, imported on first use: only the daemon touches the browser, so the
    command processes (one per tool call) skip loading the package."""
    if name in ('PWError', 'PWTimeout'):
        try:
            from invisible_playwright.sync_api import Error, TimeoutError
        except ImportError:
            sys.exit('ERROR: invisible_playwright is not installed in %s. See README.md (setup, step 3).' % config.VENV)
        globals().update(PWError=Error, PWTimeout=TimeoutError)
        return globals()[name]
    raise AttributeError(name)

NAME = os.environ.get('JOB_APPS_BROWSER', 'agent')
PROFILE = config.path('JOB_APPS_PROFILE', '~/firefox-agent')  # read again on reload (the selftests set it)
DISPLAY = os.environ.get('JOB_APPS_DISPLAY', ':2')
HEADLESS = os.environ.get('JOB_APPS_HEADLESS') == '1'
HUMANIZE = float(os.environ.get('JOB_APPS_HUMANIZE', '1.5'))  # seconds a pointer move may take; a tighter cap makes it coarser
SCREEN = tuple(int(x) for x in os.environ.get('JOB_APPS_SCREEN', '1280x800').lower().split('x'))
RUN_DIR = config.path('JOB_APPS_CACHE', '~/.cache/job-apps')
# Modules the daemon reloads when their file changes (browser.py itself needs `browser.py restart`).
RELOADABLE = ('cdp_act', 'cdp_dom', 'simplify_autofill', 'page_capture', 'discord_parse', 'selftest_lib',
              'creds', 'metrics', 'answers', 'smooth_scroll')
SOURCES = tuple(m + '.py' for m in RELOADABLE) + ('find.js', 'dom.js', 'ref.js')
FD_ENV, NOTE_ENV = 'JOB_APPS_DAEMON_FD', 'JOB_APPS_DAEMON_NOTE'  # handed to the daemon that replaces itself
IDLE_REST = 0.15  # seconds between idle pumps (a command wakes it at once)
MAX_RSS_MB = float(os.environ.get('JOB_APPS_DAEMON_MAX_RSS_MB', '1500'))  # the daemon restarts itself above this
IDLE_BEFORE_RESTART = float(os.environ.get('JOB_APPS_DAEMON_IDLE_S', '60'))  # quiet seconds first (only the selftest changes it)
RESTART_GRACE = 5 * IDLE_BEFORE_RESTART  # no restart this soon after a start, so a too-low limit cannot loop
TABS_GONE = 'tabs from before are gone (sign-ins stay)'
# Add-ons the profile needs (addons.mozilla.org slug). Firefox keeps them updated itself once installed.
ADDONS = ('simplify-jobs',)
PREFS = {
    # add-ons placed in the profile's extensions/ folder (browser.py setup) are enabled without a prompt
    'extensions.autoDisableScopes': 0,
    'extensions.enabledScopes': 15,
}
# Requests to this machine and the private network (the review UI, the router, other LAN hosts, link-local metadata
# addresses) are refused for every page and frame, so a page the agent opens cannot reach them. IPv6 literals are
# refused as a whole: job sites never use them. JOB_APPS_ALLOW_LOCAL=1 turns this off (the selftests serve pages
# from 127.0.0.1).
PRIVATE_URL = re.compile(r'^[a-z][a-z0-9+.-]*://([^/@]*@)?(\[[^\]]*\]|localhost|[^/:?#]*\.localhost|0\.0\.0\.0|127\.\d+\.\d+\.\d+|'
                         r'10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|169\.254\.\d+\.\d+|'
                         r'100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)\.?(:\d+)?([/?#]|$)', re.I)
ALLOW_LOCAL = os.environ.get('JOB_APPS_ALLOW_LOCAL') == '1'


def short(e):
    """First line of a Playwright error, without its call log."""
    s = str(e).strip()
    return s.split('\n')[0][:300] if s else e.__class__.__name__


def _drop_call_stack(task):
    for a in ('__pw_stack__', '__pw_stack_trace__'):  # attribute names from _pw/_impl/_sync_base.py
        try:
            delattr(task, a)
        except AttributeError:
            pass


def trim_playwright_tasks(ctx):
    """Playwright saves the caller's stack on every task it creates. On Python 3.14 finished tasks stay
    referenced (by the stack, and by the transport's long-lived error future), so each call leaked memory.
    When a task finishes, delete its saved stack and take it off that future. Never stops Firefox starting."""
    loop = getattr(ctx, '_loop', None)
    if loop is None:
        print('Playwright memory trim skipped: no event loop on the browser context', flush=True)
        return
    pinned = ctx
    for a in ('_impl_obj', '_connection', '_transport', 'on_error_future'):
        pinned = getattr(pinned, a, None)
    try:
        from _asyncio import future_discard_from_awaited_by as discard
    except ImportError:
        discard = None
    prev = loop.get_task_factory()

    def finished(task):
        _drop_call_stack(task)
        if pinned is not None and discard is not None:
            try:
                discard(pinned, task)
            except Exception:
                pass

    def factory(loop, coro, **kw):
        t = prev(loop, coro, **kw) if prev else asyncio.Task(coro, loop=loop, **kw)
        t.add_done_callback(finished)
        return t
    loop.set_task_factory(factory)


def host_of(url):
    return url.split('/')[2].split(':')[0] if '//' in (url or '') else ''


def host_timezone():
    try:
        return os.path.realpath('/etc/localtime').split('/zoneinfo/', 1)[1]
    except (IndexError, OSError):
        return ''


class Session:
    """Firefox launched with the persistent profile, plus tab bookkeeping. Lives in the daemon."""

    def __init__(self):
        from invisible_playwright import InvisiblePlaywright
        os.makedirs(PROFILE, exist_ok=True)
        if HEADLESS:
            os.environ['INVPW_TRUE_HEADLESS'] = '1'
        else:
            os.environ['DISPLAY'] = DISPLAY
        w, h = SCREEN
        self.ip = InvisiblePlaywright(
            profile_dir=PROFILE, headless=HEADLESS, humanize=HUMANIZE if HUMANIZE > 0 else False,
            locale='en-US', timezone=host_timezone(), extra_prefs=PREFS,
            pin={'screen.width': w, 'screen.height': h})
        self.ctx = self.ip.__enter__()
        trim_playwright_tasks(self.ctx)
        if not ALLOW_LOCAL:
            self.ctx.route(PRIVATE_URL, lambda route: route.abort('blockedbyclient'))
        self.closed = False
        self.in_command = False
        self.pending = []   # dialogs answered while no command was running
        self.ids = {}       # Page -> tab id
        self.n = 0
        self.active = None
        self.ctx.on('page', self._on_page)
        self.ctx.on('close', self._on_close)
        # context-level, so a dialog that a new tab opens before it is reported is not missed
        # (with no listener Playwright would dismiss it silently)
        self.ctx.on('dialog', self._dialog)
        for p in self.ctx.pages:
            self._on_page(p)
        self.ensure_page()

    def _on_close(self, *_):
        self.closed = True

    def _on_page(self, p):
        if p in self.ids:
            return
        self.n += 1
        self.ids[p] = 't%d' % self.n
        self.active = p  # a new tab (opened by us or by a page) comes to the front, as in a normal browser
        p.on('close', lambda *_: self._page_closed(p))

    def _page_closed(self, p):
        self.ids.pop(p, None)
        if self.active is p:
            rest = [q for q in self.pages() if q is not p]
            self.active = rest[-1] if rest else None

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
        if self.closed:
            return False
        try:
            self.ctx.cookies('https://example.invalid')  # a cheap round trip to the engine
            return True
        except Exception:
            return False

    def pump(self, ms=100):
        """Let Playwright run for ms while no command runs: events (new tabs, dialogs) are handled only while its
        loop turns."""
        for p in self.pages()[:1]:
            try:
                p.wait_for_timeout(ms)
                return
            except Exception:
                pass
        time.sleep(ms / 1000.0)

    def pages(self):
        try:
            return list(self.ctx.pages)
        except Exception:
            return []

    def ensure_page(self):
        """Keep one tab open: Firefox closes its window with its last tab."""
        if not self.pages():
            self.ctx.new_page()

    def tab_id(self, p):
        if p not in self.ids:
            self._on_page(p)
        return self.ids[p]

    def info(self, p):
        try:
            title = p.title()
        except Exception:
            title = '(loading)'
        return {'id': self.tab_id(p), 'url': p.url, 'title': title or '', 'active': p is self.active}

    def tabs(self):
        """[(info dict, Page)] in tab order. info: id, url, title, active."""
        self.ensure_page()
        return [(self.info(p), p) for p in self.pages()]

    def pick(self, tab=None):
        """(info, page): --tab N (index from `tabs`) or a tab id; default the active tab."""
        self.ensure_page()
        ps = self.pages()
        if tab is None or str(tab) == '':
            p = self.active if self.active in ps else ps[-1]
            self.active = p
            return self.info(p), p
        s = str(tab)
        if s.isdigit():
            if int(s) >= len(ps):
                raise RuntimeError('no tab %s (there are %d; see cdp_act.py tabs)' % (s, len(ps)))
            p = ps[int(s)]
        else:
            p = next((q for q in ps if self.ids.get(q) == s), None)
            if p is None:
                raise RuntimeError('no tab with id %s (see cdp_act.py tabs)' % s)
        return self.info(p), p

    def new_tab(self, url, wait='commit', timeout=15000):
        """Open url in a new tab and make it the active one. Returns the Page."""
        from invisible_playwright.sync_api import TimeoutError as PWTimeout
        p = self.ctx.new_page()
        self._on_page(p)
        self.active = p
        try:
            p.goto(url, wait_until=wait, timeout=timeout)
        except PWTimeout:
            pass
        return p

    def activate(self, p):
        p.bring_to_front()
        self.active = p

    def close_tab(self, p):
        p.close()
        self._page_closed(p)
        self.ensure_page()

    def close(self):
        try:
            self.ip.__exit__(None, None, None)  # closes Firefox; the profile keeps sign-ins and cookies
        except Exception:
            pass


def main_for(script):
    """`if __name__ == '__main__': browser.main_for('cdp_act')` in a command script."""
    code, out = dispatch(script, sys.argv[1:])
    sys.stdout.write(out)
    sys.exit(code)


def expr(target, js):
    """Evaluate a JS expression (not a function) in a page or frame and return its value."""
    return target.evaluate('() => (%s)' % js)


def state_line(page):
    try:
        s = page.evaluate('() => ({u: location.href, t: document.title, y: Math.round(scrollY),'
                          ' h: document.documentElement.scrollHeight, v: innerHeight, r: document.readyState})')
        bottom = s['y'] + s['v'] >= s['h'] - 2
        return '-> %s | %s | scrollY=%d/%d at_bottom=%s ready=%s tabs=%d' % (
            s['u'][:150], s['t'][:70], s['y'], s['h'], bottom, s['r'], len(page.context.pages))
    except Exception as e:
        return '-> (state unavailable: %s)' % short(e)


# ---------------------------------------------------------------- setup

def _amo(slug):
    with urllib.request.urlopen('https://addons.mozilla.org/api/v5/addons/addon/%s/' % slug, timeout=30) as r:
        d = json.load(r)
    f = d['current_version']['file']
    return d['guid'], f['url'], f['hash'], d['current_version']['version']


def install_addons(force=False):
    """Put each add-on in ADDONS into the profile's extensions/ folder (Firefox enables it on its next start and
    updates it itself from then on). The file is checked against the sha256 addons.mozilla.org publishes."""
    ext = os.path.join(PROFILE, 'extensions')
    os.makedirs(ext, exist_ok=True)
    for slug in ADDONS:
        guid, url, want, ver = _amo(slug)
        dest = os.path.join(ext, guid + '.xpi')
        if os.path.exists(dest) and not force:
            print('add-on %s already in the profile' % slug)
            continue
        with urllib.request.urlopen(url, timeout=120) as r:
            data = r.read()
        algo, _, digest = want.partition(':')
        if hashlib.new(algo, data).hexdigest() != digest:
            raise RuntimeError('add-on %s: download does not match the %s that addons.mozilla.org publishes' % (slug, algo))
        fd, tmp = tempfile.mkstemp(dir=ext, suffix='.part')
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp, dest)
        print('installed add-on %s %s (restart the browser to load it: browser.py restart)' % (slug, ver))


def setup(force=False):
    p = subprocess.run([sys.executable, '-m', 'invisible_playwright', 'fetch'], capture_output=True, text=True)
    print((p.stdout + p.stderr).strip().splitlines()[-1:] or ['engine fetch: no output'])
    if p.returncode != 0:
        raise RuntimeError('engine download failed:\n' + (p.stdout + p.stderr)[-1500:])
    install_addons(force)


# ---------------------------------------------------------------- daemon

def _paths():
    base = os.path.join(RUN_DIR, 'browser-%s' % NAME)
    return base + '.sock', base + '.pid', base + '.log'


def _stamp(files):
    out = []
    for f in files:  # the command modules live in several scripts/ folders
        try:
            out.append(os.path.getmtime(config.script(f)))
        except OSError:
            out.append(0)
    return tuple(out)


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


def rss_mb():
    """Resident memory of this process in MB (0 where /proc is missing)."""
    try:
        for line in open('/proc/self/status'):
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) / 1024.0
    except (OSError, ValueError):
        pass
    return 0.0


def _restart_if_too_big(srv, sess, idle, age):
    """Restart the daemon when its memory is over the limit and it has been quiet for a while, or at once when
    it is far over (1.5x). Never right after a start (age = seconds since then)."""
    if MAX_RSS_MB <= 0 or age < RESTART_GRACE:
        return
    mb = rss_mb()
    if mb > 1.5 * MAX_RSS_MB or (mb > MAX_RSS_MB and idle >= IDLE_BEFORE_RESTART):
        _reexec(srv, sess, mb)


def _reexec(srv, sess, mb):
    """Close Firefox and start this daemon over again in the same process id, so the Python heap is returned.
    The listening socket stays open (a command that arrives meanwhile waits in its queue); the next command's
    output says what happened."""
    print('%s daemon memory is %d MB (limit %d); restarting it' % (time.strftime('%H:%M:%S'), mb, MAX_RSS_MB), flush=True)
    if sess is not None:
        sess.close()
    _kill_profile_pids()
    srv.set_inheritable(True)
    os.environ[FD_ENV] = str(srv.fileno())
    os.environ[NOTE_ENV] = ('note: the browser daemon restarted itself (it had grown to %d MB); Firefox was restarted, %s\n'
                            % (mb, TABS_GONE))
    os.execv(sys.executable, [sys.executable, config.script('browser.py'), 'serve'])


def _listen(sock_path):
    """The listening socket: the one a restarting daemon passed on, or a new one. None if another daemon serves."""
    fd = os.environ.pop(FD_ENV, None)
    srv = None
    if fd:
        try:
            srv = socket.socket(fileno=int(fd))
            if srv.getsockname() != sock_path:
                raise OSError('not the daemon socket')
            srv.set_inheritable(False)
        except (ValueError, OSError):
            if srv is not None:
                srv.close()
            srv = None
    if srv is None:
        if os.path.exists(sock_path):
            try:
                c = socket.socket(socket.AF_UNIX)
                c.connect(sock_path)
                c.close()
                return None
            except OSError:
                os.unlink(sock_path)
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(sock_path)
        os.chmod(sock_path, 0o600)
        srv.listen(16)
    srv.setblocking(False)
    return srv


def serve():
    sock_path, pid_path, _ = _paths()
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    srv = _listen(sock_path)
    if srv is None:
        print('another daemon is already serving %s' % sock_path)
        return
    with open(pid_path, 'w') as f:
        f.write(str(os.getpid()))
    restart_note = os.environ.pop(NOTE_ENV, '')
    self_stamp, stamp = _stamp(['browser.py']), _stamp(SOURCES)
    sess, checked, launched_before = None, 0.0, False
    started = last_command = time.time()
    print('%s serving browser %s (profile %s) on %s' % (time.strftime('%H:%M:%S'), NAME, PROFILE, sock_path), flush=True)
    try:
        while True:
            try:
                conn, _ = srv.accept()
            except BlockingIOError:
                if sess is None:
                    time.sleep(0.2)
                    continue
                if time.time() - checked > 2:
                    checked = time.time()
                    _restart_if_too_big(srv, sess, checked - last_command, checked - started)
                    if not sess.alive():
                        print('%s Firefox is gone' % time.strftime('%H:%M:%S'), flush=True)
                        sess.close()
                        sess = None
                        continue
                sess.pump()
                select.select([srv], [], [], IDLE_REST)  # fewer idle Playwright calls: less CPU and slower memory growth
                continue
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
                if req.get('op') == 'status':
                    _send(conn, {'code': 0, 'out': 'Firefox %s, %d tab(s)\n' % (
                        'running' if sess is not None and sess.alive() else 'not started', len(sess.pages()) if sess else 0)})
                    continue
                notes, restart_note = restart_note, ''
                if _stamp(SOURCES) != stamp:
                    stamp = _stamp(SOURCES)
                    for m in RELOADABLE:
                        sys.modules.pop(m, None)
                    print('%s sources changed; command modules reloaded' % time.strftime('%H:%M:%S'), flush=True)
                if _stamp(['browser.py']) != self_stamp:
                    notes += ('note: browser.py changed since this browser daemon started; run `scripts/browser/browser.py restart` '
                              'to use the new code (restarts Firefox: open tabs close, sign-ins stay)\n')
                if sess is None or not sess.alive():
                    if sess is not None:
                        sess.close()
                    try:
                        sess = Session()
                    except Exception as e:
                        sess = None
                        _send(conn, {'code': 1, 'out': notes + 'ERROR: Firefox did not start: %s\n' % short(e)})
                        continue
                    print('%s Firefox started' % time.strftime('%H:%M:%S'), flush=True)
                    if launched_before:
                        notes += 'note: Firefox had stopped and was started again; ' + TABS_GONE + '\n'
                    launched_before = True
                code, out = _run_script(sess, req['script'], req['argv'])
                try:
                    _send(conn, {'code': code, 'out': notes + out})
                except OSError:
                    pass
                print('%s %s %s -> %d' % (time.strftime('%H:%M:%S'), req['script'], (req['argv'] or [''])[0], code), flush=True)
            last_command = time.time()
            _restart_if_too_big(srv, sess, 0, last_command - started)  # only when far over the limit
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


def _answers(sock_path):
    """True when a daemon accepts connections on the socket. The file exists from bind(), a moment before listen()."""
    c = socket.socket(socket.AF_UNIX)
    c.settimeout(2)
    try:
        c.connect(sock_path)
        return True
    except OSError:
        return False
    finally:
        c.close()


def _start_daemon():
    """Start a daemon (unless one already answers) and wait until it accepts connections."""
    sock_path, pid_path, log_path = _paths()
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    if not _answers(sock_path):
        log = open(log_path, 'a')
        subprocess.Popen([sys.executable, config.script('browser.py'), 'serve'], stdin=subprocess.DEVNULL,
                         stdout=log, stderr=log, start_new_session=True, cwd=HERE)
    end = time.time() + 20
    while time.time() < end:
        if _answers(sock_path):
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
    """Close Firefox cleanly and end the daemon. Returns False if it had to be killed (or none was running)."""
    try:
        _request({'op': 'stop'}, 60)
        end = time.time() + 30
        while os.path.exists(_paths()[0]) and time.time() < end:
            time.sleep(0.2)
        return True
    except Exception:
        pass
    kill_daemon()
    return False


def _profile_pids():
    """Processes started with this profile (the Firefox the daemon launched), found by their command line."""
    out = []
    for pid in os.listdir('/proc'):
        if pid.isdigit() and int(pid) != os.getpid():
            try:
                if PROFILE.encode() in open('/proc/%s/cmdline' % pid, 'rb').read().split(b'\0'):
                    out.append(int(pid))
            except OSError:
                pass
    return out


def _kill_profile_pids():
    """Kill any Firefox left on the profile, which would otherwise keep it locked."""
    for pid in _profile_pids():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def kill_daemon():
    sock_path, pid_path, _ = _paths()
    try:
        os.kill(int(open(pid_path).read().strip()), signal.SIGKILL)
    except Exception:
        pass
    _kill_profile_pids()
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


def dispatch(script, argv, timeout=None):
    """Entry point of the command scripts: run `script.run(sess, argv)` in the daemon, starting it if needed.
    Returns (exit code, output). Notes about the daemon itself are printed straight away."""
    timeout = timeout or _timeout_for(argv)
    for attempt in range(3):
        try:
            resp = _request({'script': script, 'argv': argv}, timeout)
        except FileNotFoundError:
            try:
                _start_daemon()
            except Unavailable as e:
                return 1, 'ERROR: %s\n' % e
            continue
        except socket.timeout:
            kill_daemon()
            return 1, ('ERROR: the command did not finish within %d s; the browser daemon and Firefox were restarted. '
                       'Open tabs are gone: reopen the page and retry.\n' % timeout)
        except (Unavailable, OSError, ValueError) as e:
            kill_daemon()
            print('note: browser daemon problem (%s); retrying' % e)
            continue
        return resp['code'], resp['out']
    return 1, 'ERROR: the browser daemon could not be reached (log %s)\n' % _paths()[2]


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'serve':
        serve()
    elif cmd == 'stop':
        print('stopped' if stop_daemon() else 'no daemon answered; killed any leftover')
    elif cmd == 'restart':
        stop_daemon()
        code, out = dispatch('cdp_act', ['tabs'])
        sys.stdout.write(out)
        sys.exit(code)
    elif cmd == 'setup':
        setup(force='--force' in sys.argv)
    elif cmd == 'status':
        sp, pp, lp = _paths()
        try:
            out = _request({'op': 'status'}, 10)['out'].strip()
        except Exception:
            out = 'not running'
        print('browser daemon %s: %s (profile %s, log %s)' % (NAME, out if os.path.exists(sp) else 'not running', PROFILE, lp))
    else:
        print(__doc__)
