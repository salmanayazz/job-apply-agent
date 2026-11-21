#!/usr/bin/env python3
"""Selftest for the review UI. Uses a temp dir; touches no real data."""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request

tmp = tempfile.mkdtemp()
for k, v in (('JOB_APPS_DATA_DIR', 'data'), ('JOB_APPS_UI_DATA', 'ui'), ('JOB_APPS_RECORDS', 'applications'),
             ('JOB_APPS_RUN_LOGS', 'run_logs'), ('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_LISTING', 'current_listing.json'),
             ('JOB_APPS_LOCK', 'lock'), ('JOB_APPS_EVENTS', 'events.jsonl')):
    os.environ[k] = os.path.join(tmp, v)
    os.makedirs(os.path.join(tmp, v), exist_ok=True) if '.' not in v and v != 'lock' else None
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store  # noqa: E402
import server  # noqa: E402

J = 'https://jobright.ai/jobs/info/'
A, B, C = J + 'a' * 24, J + 'b' * 24, J + 'c' * 24
# two rounds; round 2 retries listing A
with open(os.path.join(tmp, 'run_logs', '2026-11-20T10-00-00Z.jsonl'), 'w') as f:
    f.write(json.dumps({'listing': 'Acme - SWE Intern', 'keys': {'url': A, 'role': 'acme|swe intern|toronto on'}, 'status': 'FAILED',
                        'reason': 'dropdown would not open', 'step': 'page 2', 'detail': 'STAGE: page 2'}) + '\n')
    f.write(json.dumps({'listing': 'Beta - Dev Intern', 'keys': {'url': B, 'role': 'beta|dev intern|seattle wa'}, 'status': 'BLOCKED',
                        'reason': 'prescreen CITIZEN: needs U.S. citizenship'}) + '\n')
with open(os.path.join(tmp, 'run_logs', '2026-11-21T10-00-00Z.jsonl'), 'w') as f:
    f.write(json.dumps({'listing': 'Acme - SWE Intern', 'keys': {'url': A, 'role': 'acme|swe intern|toronto on'}, 'status': 'APPLIED',
                        'reason': 'confirmation seen'}) + '\n')
    f.write(json.dumps({'listing': 'Gamma Robotics - Platform Intern', 'keys': {'url': C, 'role': 'gamma robotics|platform intern|austin tx'},
                        'status': 'NOT_ATTEMPTED', 'reason': 'run ended'}) + '\n')
with open(os.path.join(tmp, 'data', 'attempted_jobs.txt'), 'w') as f:
    f.write('2026-11-20T10:20:00Z | %s | acme|swe intern|toronto on | FAILED | 1 | dropdown\n' % A)
    f.write('2026-11-21T10:30:00Z | %s | acme|swe intern|toronto on | APPLIED | 1 | confirmation seen\n' % A)
with open(os.path.join(tmp, 'answers', '20261121T101000Z_jobright-ai-jobs-info-aaa.jsonl'), 'w') as f:
    for r in ({'ts': '2026-11-21T10:10:00Z', 'kind': 'set', 'listing': A, 'cmd': 'type', 'label': 'Phone', 'value': '555', 'shown': '555'},
              {'ts': '2026-11-21T10:11:00Z', 'kind': 'set', 'listing': A, 'cmd': 'select', 'label': 'Gender', 'value': 'Male', 'shown': 'Female'},
              {'ts': '2026-11-21T10:12:00Z', 'kind': 'snapshot', 'listing': A, 'title': 'Apply', 'host': 'boards.greenhouse.io',
               'fields': [{'label': 'Phone', 'value': '555', 'required': True}, {'label': 'Why us?', 'value': '', 'required': False}]},
              {'ts': '2026-11-21T10:30:00Z', 'kind': 'outcome', 'listing': A, 'status': 'APPLIED', 'reason': 'confirmation seen'}):
        f.write(json.dumps(r) + '\n')

fails = 0


def check(name, cond, detail=''):
    global fails
    print(('ok   ' if cond else 'FAIL ') + name + ('' if cond else ' :: %s' % (detail,)))
    fails += not cond


created = store.refresh(force=True)
check('import makes one attempt per listing per round', created == 4, created)
check('import is idempotent', store.refresh(force=True) == 0)
rs = store.rounds()
check('two rounds, newest first', [r['run'] for r in rs] == ['2026-11-21T10-00-00Z', '2026-11-20T10-00-00Z'], rs)
check('round counts, prescreen counted as skipped', rs[1]['counts']['FAILED'] == 1 and rs[1]['counts']['SKIPPED'] == 1
      and rs[0]['counts']['APPLIED'] == 1 and rs[0]['counts']['OTHER'] == 1, rs)
t = store.totals()
check('totals', t['total'] == 4 and t['rounds'] == 2 and t['success_rate'] == 50.0, t)
hits = store.attempts(q='acme')
check('search finds a company across rounds', len(hits) == 2 and {h['run'] for h in hits} == {r['run'] for r in rs}, hits)
check('search by several words of the role', [h['company'] for h in store.attempts(q='platform gamma')] == ['Gamma Robotics'])
check('filter by round and status', len(store.attempts(run='2026-11-20T10-00-00Z', status='FAILED')) == 1)
applied = store.attempts(status='APPLIED')[0]
g = store.get(applied['id'])
check('answers matched to the attempt in its round', g['answers'] and len(g['answers']['pages']) == 1
      and g['answers']['pages'][0]['fields'][0] == {'label': 'Phone', 'value': '555', 'required': True}, g.get('answers'))
check('answers keep the agent actions and outcome', len(g['answers']['actions']) == 2 and g['answers']['outcome']['status'] == 'APPLIED')
check('country derived from the role key', g['country'] == 'CANADA' and store.get(store.attempts(q='beta')[0]['id'])['country'] == 'US')
check('other attempts at the same listing are linked', len(g['other_attempts']) == 1 and g['other_attempts'][0]['status'] == 'FAILED')
failed = store.attempts(status='FAILED')[0]['id']
check('the failed attempt was not given the later round\'s answers', store.get(failed)['answers'] is None)

store.set_review(applied['id'], 'failure', 'wrong gender answer')
store.refresh(force=True)
m = store.get(applied['id'])
check('verdict persists across import', m['verdict'] == 'failure' and m['notes'] == 'wrong gender answer')
try:
    store.set_review(applied['id'], 'maybe')
    check('bad verdict rejected', False)
except store.Err:
    check('bad verdict rejected', True)

# reapply
store.request_reapply(failed)
check('reapply queues the listing', store.get(failed)['reapply'] and store.attempts(q='acme')[0]['reapply'] == 'pending')
import reapply  # noqa: E402
check('reapply row has the listing fields', reapply.queue_rows()[0]['rk'] == 'acme|swe intern|toronto on'
      and reapply.queue_rows()[0]['country'] == 'CANADA')
store.cancel_reapply(failed)
check('cancel removes it', not store.get(failed)['reapply'] and not reapply.pending())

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
store.snapshot(applied['id'], html_file=mf, url='https://boards.greenhouse.io/acme/jobs/1')
g = store.get(applied['id'])
check('posting saved with its text and URL', g['has_posting'] and 'Hello Job' in g['posting_text']
      and g['posting_url'] == 'https://boards.greenhouse.io/acme/jobs/1', g.get('posting_url'))
rf = os.path.join(tmp, 'r.pdf')
open(rf, 'wb').write(b'%PDF-1.4 fake')
check('attach resume', store.attach_resume(applied['id'], rf)['has_resume'])
for bad in ('../etc', '20261121T000000Z_' + 'z' * 12):
    try:
        store._dir(bad)
        check('bad id rejected: ' + bad, False)
    except store.Err:
        check('bad id rejected: ' + bad, True)

srv = server.make(0)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = 'http://127.0.0.1:%d' % port


def call(method, path, body=None, ctype='application/json'):
    req = urllib.request.Request(base + path, json.dumps(body or {}).encode() if method != 'GET' else None,
                                 {'Content-Type': ctype} if method != 'GET' else {}, method=method)
    try:
        r = urllib.request.urlopen(req)
        return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


st, body, _ = call('GET', '/')
check('GET / serves the page', st == 200 and b'id="search"' in body and b'reapply' in body)
st, body, _ = call('GET', '/api/rounds')
check('GET /api/rounds', st == 200 and len(json.loads(body)['rounds']) == 2 and json.loads(body)['totals']['total'] == 4)
st, body, _ = call('GET', '/api/attempts?q=acme&run=2026-11-21T10-00-00Z')
check('GET /api/attempts with search and round', st == 200 and len(json.loads(body)) == 1)
st, body, _ = call('POST', '/api/attempts/' + applied['id'], {'verdict': 'success', 'notes': 'x'})
check('POST sets verdict', st == 200 and json.loads(body)['verdict'] == 'success')
st, body, _ = call('POST', '/api/attempts/' + applied['id'], {'verdict': 'failure'}, ctype='text/plain')
check('POST without a JSON content type is refused', st == 400 and store.get(applied['id'])['verdict'] == 'success')
st, body, _ = call('POST', '/api/attempts/%s/reapply' % failed)
check('POST reapply', st == 200 and json.loads(body)['reapply'])
st, body, _ = call('DELETE', '/api/attempts/%s/reapply' % failed)
check('DELETE reapply', st == 200 and not json.loads(body)['reapply'])
st, body, h = call('GET', '/attempts/%s/posting.html' % applied['id'])
check('posting.html served with a CSP that blocks scripts and forms', st == 200 and "default-src 'none'" in h['Content-Security-Policy']
      and 'script-src' not in h['Content-Security-Policy'] and "form-action 'none'" in h['Content-Security-Policy'])
st, body, _ = call('GET', '/attempts/%s/resume.pdf' % applied['id'])
check('resume.pdf served', st == 200 and body.startswith(b'%PDF'))
st, body, _ = call('GET', '/attempts/%s/posting.html' % failed)
check('missing posting is a 404', st == 404)
st, body, _ = call('GET', '/attempts/..%2f..%2fetc/posting.html')
check('path tricks are a 404', st == 404)
for addr, ok in (('127.0.0.1', True), ('192.168.1.20', True), ('10.0.0.5', True), ('172.20.1.1', True), ('100.101.2.3', True),
                 ('fd00::1', True), ('::ffff:192.168.1.2', True), ('8.8.8.8', False), ('172.32.0.1', False), ('2001:4860::1', False)):
    check('private client %s -> %s' % (addr, ok), server.private_client(addr) == ok)
for host, ok in (('127.0.0.1:8765', True), ('192.168.1.20:8765', True), ('[fd00::1]:8765', True), ('localhost:8765', True),
                 ('evil.example.com:8765', False), ('', False)):
    check('Host header %r -> %s' % (host, ok), server.allowed_host(host) == ok)
server.EXTRA_HOSTS[:] = ['jobs.home.arpa', '.lan.example']
for host, ok in (('jobs.home.arpa:8765', True), ('JOBS.home.arpa.', True), ('vm.lan.example', True), ('lan.example.evil.com', False),
                 ('evil.example.com', False)):
    check('allowed Host %r -> %s' % (host, ok), server.allowed_host(host) == ok)
server.EXTRA_HOSTS[:] = ['*']
check('--allow-host * accepts any name', server.allowed_host('anything.example:8765'))
server.EXTRA_HOSTS[:] = []
req = urllib.request.Request(base + '/api/rounds', headers={'Host': 'rebind.attacker.com'})
try:
    urllib.request.urlopen(req)
    check('a foreign Host header gets 403', False)
except urllib.error.HTTPError as e:
    check('a foreign Host header gets 403', e.code == 403)
srv.shutdown()
print('FAILED %d' % fails if fails else 'ALL OK')
sys.exit(1 if fails else 0)
