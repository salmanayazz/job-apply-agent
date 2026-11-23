#!/usr/bin/env python3
"""A minimal Chrome driver for discord_parse.py --browser (Discord only; applications stay in the Firefox daemon).

Discord kept logging out of the patched Firefox profile, so Discord has a Chrome of its own: profile
~/chrome-agent (JOB_APPS_CHROME_PROFILE), debugging port 9223 (JOB_APPS_CHROME_PORT), headless, started for
one reading and stopped afterwards so the cookies are flushed to the profile. It never touches the Firefox
daemon, so it is safe while a run is applying.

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

HERE = os.path.dirname(os.path.abspath(__file__))
for _root in (os.path.dirname(HERE), os.path.expanduser('~/job-apps')):
    _sp = os.path.join(_root, '.venv', 'lib', 'python%d.%d' % sys.version_info[:2], 'site-packages')
    if os.path.isdir(_sp) and _sp not in sys.path:
        sys.path.append(_sp)
import websocket  # noqa: E402  (websocket-client)

PROFILE = os.environ.get('JOB_APPS_CHROME_PROFILE', os.path.expanduser('~/chrome-agent'))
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


@contextlib.contextmanager
def chrome(url='about:blank', headless=True):
    """Start Chrome on the profile, yield the first Page, then stop Chrome (SIGTERM, so cookies are written)."""
    args = ['google-chrome', '--remote-debugging-port=%d' % PORT, '--user-data-dir=' + PROFILE, '--no-first-run',
            '--no-default-browser-check', '--window-size=1280,900', url]
    env = dict(os.environ)
    if headless:
        args.insert(1, '--headless=new')
    else:
        env['DISPLAY'] = os.environ.get('JOB_APPS_DISPLAY', ':2')
    log = open(os.path.expanduser('~/.cache/job-apps/chrome-discord.log'), 'ab') if os.path.isdir(
        os.path.expanduser('~/.cache/job-apps')) else subprocess.DEVNULL
    proc = subprocess.Popen(args, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    page = None
    try:
        target = None
        for _ in range(60):
            time.sleep(0.5)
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
        env = dict(os.environ, DISPLAY=os.environ.get('JOB_APPS_DISPLAY', ':2'))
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
