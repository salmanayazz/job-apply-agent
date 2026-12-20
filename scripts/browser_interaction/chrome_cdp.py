#!/usr/bin/env python3
"""A minimal Chrome driver for discord_parse.py --browser (Discord only; applications stay in the Firefox daemon).

Discord kept logging out of the patched Firefox profile, so Discord has a Chrome of its own: profile
~/chrome-agent (JOB_APPS_CHROME_PROFILE), debugging port 9223 (JOB_APPS_CHROME_PORT), headless, started for
one reading and stopped afterwards so the cookies are flushed to the profile. It never touches the Firefox
daemon, so it is safe while a run is applying. Chrome dies with the reader that started it, even when the reader
is SIGKILLed (collect.py's timeout does that); a leftover headless Chrome on the profile is stopped before a new one
starts, and a reader never talks to a Chrome it did not start (one leftover served stale reads for 20 h).

  chrome_cdp.py login    open a visible Chrome on the VNC display (:2) with that profile so the owner can sign in
                         to Discord by hand once; close the window when done
  chrome_cdp.py status   print whether the profile is signed in to Discord (starts and stops a headless Chrome)
"""
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

config.use_venv()  # websocket-client
import websocket  # noqa: E402  (websocket-client)

PROFILE = config.CHROME_PROFILE
PORT = int(os.environ.get('JOB_APPS_CHROME_PORT', '9223'))
BASE = 'http://127.0.0.1:%d' % PORT


class Page:
    """One tab. evaluate() takes a JS function expression, like Playwright's page.evaluate."""

    def __init__(self, target):
        self.id = target['id']
        self.ws = websocket.create_connection(target['webSocketDebuggerUrl'], timeout=60, suppress_origin=True)
        self._n = 0

    def send(self, method, **params):
        self._n += 1
        self.ws.send(json.dumps({'id': self._n, 'method': method, 'params': params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get('id') == self._n:
                if 'error' in msg:
                    raise RuntimeError('%s: %s' % (method, msg['error'].get('message')))
                return msg.get('result', {})

    def evaluate(self, fn):
        r = self.send('Runtime.evaluate', expression='(%s)()' % fn, returnByValue=True, awaitPromise=True)
        if r.get('exceptionDetails'):
            raise RuntimeError(r['exceptionDetails'].get('exception', {}).get('description') or 'evaluation failed')
        return r.get('result', {}).get('value')

    def goto(self, url, wait_until=None, timeout=30000):
        self.send('Page.navigate', url=url)

    def close(self):
        with contextlib.suppress(Exception):
            self.ws.close()


def _http(path, method='GET'):
    req = urllib.request.Request(BASE + path, method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode() or 'null')


def _profile_chromes():
    """Main processes of any Chrome on PROFILE, as (pid, cmdline args)."""
    out = []
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        try:
            with open('/proc/%s/cmdline' % d, 'rb') as f:
                argv = f.read().decode('utf-8', 'replace').replace('\0', ' ').split()  # Chrome rewrites its title space-joined
        except OSError:
            continue
        if argv and '--user-data-dir=' + PROFILE in argv and not any(a.startswith('--type=') for a in argv):
            out.append((int(d), argv))
    return out


def _stop_leftovers():
    """A reader killed before its finally (e.g. collect.py's timeout SIGKILLs it) left its headless Chrome
    running: it holds the profile lock, so a new Chrome would abort and the reader would talk to the stale one.
    Stop such leftovers; refuse if the owner's visible sign-in window (`login`) has the profile open."""
    left = _profile_chromes()
    if any('--headless=new' not in argv for _, argv in left):
        raise RuntimeError('a visible Chrome has the profile %s open (chrome_cdp.py login?); close it first' % PROFILE)
    for sig, wait in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
        for pid, _ in left:
            with contextlib.suppress(Exception):
                os.killpg(pid, sig) if os.getpgid(pid) == pid else os.kill(pid, sig)
        for _ in range(wait * 4):
            left = _profile_chromes()
            if not left:
                return
            time.sleep(0.25)
    raise RuntimeError('a leftover Chrome on %s (pid %s) did not stop' % (PROFILE, ', '.join(str(p) for p, _ in left)))


def _die_with_parent():
    """In the Chrome child: get SIGTERM when the reader that started it dies, even by SIGKILL."""
    import ctypes
    ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG


@contextlib.contextmanager
def chrome(url='about:blank', headless=True):
    """Start Chrome on the profile, yield the first Page, then stop Chrome (SIGTERM, so cookies are written)."""
    _stop_leftovers()
    args = ['google-chrome', '--remote-debugging-port=%d' % PORT, '--user-data-dir=' + PROFILE, '--no-first-run',
            '--no-default-browser-check', '--window-size=1280,900', url]
    env = dict(os.environ)
    if headless:
        args.insert(1, '--headless=new')
    else:
        env['DISPLAY'] = config.DISPLAY
    log = open(os.path.join(config.CACHE_DIR, 'chrome-discord.log'), 'ab') if os.path.isdir(config.CACHE_DIR) else subprocess.DEVNULL
    proc = subprocess.Popen(args, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
                            preexec_fn=_die_with_parent)
    page = None
    try:
        target = None
        for _ in range(60):
            time.sleep(0.5)
            if proc.poll() is not None:  # never fall back to some other Chrome that answers on the port
                raise RuntimeError('Chrome exited at start (code %s); see chrome-discord.log in %s' % (proc.returncode, config.CACHE_DIR))
            try:
                target = next((t for t in _http('/json/list') if t.get('type') == 'page'), None)
            except Exception:
                target = None
            if target:
                break
        if not target:
            raise RuntimeError('Chrome did not open debugging port %d in 30 s (is another Chrome using %s?)' % (PORT, PROFILE))
        page = Page(target)
        yield page
    finally:
        if page:
            page.close()
        with contextlib.suppress(Exception):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=15)
        except Exception:
            with contextlib.suppress(Exception):
                os.killpg(proc.pid, signal.SIGKILL)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if cmd == 'login':
        env = dict(os.environ, DISPLAY=config.DISPLAY)
        subprocess.run(['google-chrome', '--user-data-dir=' + PROFILE, '--no-first-run', '--no-default-browser-check',
                        'https://discord.com/login'], env=env)
        return 0
    with chrome('https://discord.com/channels/@me') as page:
        for _ in range(30):
            time.sleep(1)
            path = page.evaluate('() => location.pathname')
            if path.startswith('/login') or page.evaluate('() => !!document.querySelector("nav, [class*=sidebar]")'):
                break
        print('logged out' if path.startswith('/login') else 'signed in (%s)' % path)
        return 1 if path.startswith('/login') else 0


if __name__ == '__main__':
    sys.exit(main())
