#!/usr/bin/env python3
"""Selftest for the review UI. Uses a temp dir; touches no real data."""
import json
import os
import sys
import tempfile
import threading
import urllib.request

tmp = tempfile.mkdtemp()
os.environ['JOB_APPS_DATA_DIR'] = tmp
os.environ['JOB_APPS_UI_DATA'] = os.path.join(tmp, 'ui')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store
import server

with open(os.path.join(tmp, 'applied_jobs.txt'), 'w') as f:
    f.write('2026-11-13T17:36:20Z | Acme | Intern | https://example.com/job/1 | k1 | r1\n')
    f.write('2026-11-18T10:00:00Z | Beta | Dev | https://example.com/job/2 | k2 | r2\n')

fails = 0


def check(name, cond):
    global fails
    print(('ok   ' if cond else 'FAIL ') + name)
    fails += not cond


apps = store.list_apps()
check('sync creates 2', len(apps) == 2)
check('sorted newest first', apps[0]['company'] == 'Beta')
check('sync idempotent', store.sync() == 0 and len(store.list_apps()) == 2)
aid = apps[0]['id']
store.set_review(aid, 'failure', 'blocked by captcha')
store.sync()
m = store.get(aid)
check('verdict persists across sync', m['verdict'] == 'failure' and m['notes'] == 'blocked by captcha')
try:
    store.set_review(aid, 'maybe')
    check('bad verdict rejected', False)
except store.Err:
    check('bad verdict rejected', True)
check('list filter', len(store.list_apps('failure')) == 1)
check('next-unreviewed', store.next_unreviewed()['company'] == 'Acme')

mh = (b'MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary="B"; type="text/html"\r\n\r\n'
      b'--B\r\nContent-Type: text/html\r\nContent-Location: https://x.com/\r\n\r\n'
      b'<html><head><link rel="stylesheet" href="https://x.com/a.css"><script>evil()</script></head>'
      b'<body><h1>Hello Job</h1><img src="https://x.com/i.png"></body></html>\r\n'
      b'--B\r\nContent-Type: text/css\r\nContent-Location: https://x.com/a.css\r\n\r\n'
      b'h1{color:red;background:url(https://x.com/i.png)}\r\n'
      b'--B\r\nContent-Type: image/png\r\nContent-Transfer-Encoding: base64\r\nContent-Location: https://x.com/i.png\r\n\r\n'
      b'iVBORw0KGgo=\r\n--B--\r\n')
out = store.mhtml_to_html(mh)
check('mhtml: script removed', 'evil()' not in out)
check('mhtml: css inlined', '<style>' in out and 'color:red' in out)
check('mhtml: image data uri', 'data:image/png;base64,' in out and 'https://x.com/i.png' not in out)
mf = os.path.join(tmp, 'p.mhtml')
open(mf, 'wb').write(mh)
store.snapshot(aid, html_file=mf)
g = store.get(aid)
check('snapshot saved + page_text', g['has_page'] and 'Hello Job' in g['page_text'])

rf = os.path.join(tmp, 'r.pdf')
open(rf, 'wb').write(b'%PDF-1.4 fake')
check('attach resume', store.attach_resume(aid, rf)['has_resume'])
try:
    store._dir('../etc')
    check('id traversal rejected', False)
except store.Err:
    check('id traversal rejected', True)

srv = server.make(0)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = 'http://127.0.0.1:%d' % port
check('GET /', b'verdict-success' in urllib.request.urlopen(base + '/').read())
check('GET /api/apps', len(json.load(urllib.request.urlopen(base + '/api/apps'))) == 2)
req = urllib.request.Request(base + '/api/apps/' + aid, json.dumps({'verdict': 'success', 'notes': 'x'}).encode(),
                             {'Content-Type': 'application/json'})
check('POST sets verdict', json.load(urllib.request.urlopen(req))['verdict'] == 'success')
r = urllib.request.urlopen(base + '/apps/%s/page.html' % aid)
check('page.html has CSP', "default-src 'none'" in r.headers['Content-Security-Policy'])
check('resume.pdf served', urllib.request.urlopen(base + '/apps/%s/resume.pdf' % aid).read().startswith(b'%PDF'))
try:
    urllib.request.urlopen(base + '/apps/%s/page.html' % store.list_apps()[1]['id'])
    check('uncaptured page 404', False)
except urllib.error.HTTPError as e:
    check('uncaptured page 404', e.code == 404)
srv.shutdown()
print('FAILED %d' % fails if fails else 'ALL OK')
sys.exit(1 if fails else 0)
