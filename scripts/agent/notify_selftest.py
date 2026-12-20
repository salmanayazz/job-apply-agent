#!/usr/bin/env python3
"""Self-test for notify.py: message splitting, 429 retry, the digest format. Sends nothing (the HTTP call is replaced)."""
import json
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='notify_test_')
for k, v in (('JOB_APPS_DATA_DIR', 'data'), ('JOB_APPS_RUN_LOGS', 'run_logs'), ('JOB_APPS_RECORDS', 'applications'),
             ('JOB_APPS_ANSWERS', 'answers'), ('JOB_APPS_EVENTS', 'events.jsonl'), ('JOB_APPS_LISTING', 'current_listing.json'),
             ('JOB_APPS_SECRETS_DIR', 'keys'), ('JOB_APPS_LOCK', 'lock')):
    os.environ[k] = os.path.join(tmp, v)
for d in ('data', 'run_logs', 'applications', 'answers', 'keys'):
    os.makedirs(os.path.join(tmp, d))
os.environ.pop('DISCORD_WEBHOOK', None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import notify  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


sent = []
replies = []
notify._post = lambda url, content: (sent.append((url, content)), replies.pop(0) if replies else (204, ''))[1]
notify.time.sleep = lambda s: None

check('no webhook: nothing sent', notify.send_one('hi') is False and not sent)
os.environ['DISCORD_WEBHOOK'] = 'https://discord.test/hook/abc'
check('send', notify.send_one('hi') and sent[-1] == ('https://discord.test/hook/abc', 'hi'))
replies[:] = [(429, json.dumps({'retry_after': 0.1})), (204, '')]
n = len(sent)
check('429 is retried once', notify.send_one('again') and len(sent) == n + 2)
replies[:] = [(500, ''), (500, '')]
check('two failures give up', notify.send_one('x') is False)
pieces = notify.split_text('\n'.join('line %d %s' % (i, 'x' * 50) for i in range(100)))
check('split under the limit at line breaks', all(len(p) <= 1900 for p in pieces) and len(pieces) > 1 and '\n'.join(pieces).count('line ') == 100)
check('user agent names the pipeline only', notify.USER_AGENT == 'job-apps-pipeline/1.0')

import llm_settings  # noqa: E402
llm_settings.set_pipeline(timezone='America/Vancouver')
day = '2026-12-01'
URL = 'https://jobs.test/'
with open(os.path.join(tmp, 'run_logs', llm_settings.run_name(day) + '.jsonl'), 'w') as f:
    for i, (co, st, why) in enumerate((('Acme', 'APPLIED', 'ok'), ('Beta', 'FAILED', 'the form rejected the phone number'),
                                       ('Gamma', 'INELIGIBLE', 'prescreen CITIZEN'), ('Delta', 'BLOCKED', 'needs a cover letter'))):
        f.write(json.dumps({'listing': '%s - Intern %d' % (co, i), 'keys': {'url': URL + str(i), 'role': '%s|intern %d|toronto on' % (co.lower(), i)},
                            'status': st, 'reason': why}) + '\n')
msgs = notify.digest_messages(day)
text = '\n'.join(msgs)
check('digest has the run block and counts', text.startswith('**Run %s**' % llm_settings.run_name(day)) and 'applied 1' in text and 'failed 1' in text
      and 'blocked 1' in text and 'skipped 1' in text, text)
check('applied group', '## Applied (1)' in text and '- **Acme** - Intern 0' in text, text)
check('failed group has reasons, ineligible is not listed', '## Failed (2)' in text and 'Reason: the form rejected' in text and 'Gamma' not in text, text)
check('no links', 'http' not in text)
check('no Retries line without retries', 'Retries' not in text and '(on retry)' not in text)
import attempt  # noqa: E402
rid, rrid = attempt.make_id(URL + 'r1', '2026-12-01T10:00:00Z'), attempt.make_id(URL + 'r1', '2026-12-01T11:00:00Z')
for aid, st, extra in ((rid, 'FAILED', {'next_attempt': rrid, 'try': 1}), (rrid, 'APPLIED', {'previous_attempt': rid, 'try': 2})):
    attempt.save(attempt.new_meta(aid, run=llm_settings.run_name(day), company='Retryco', role='Intern', status=st, started='2026-12-01T10:00:00Z',
                                  finished='2026-12-01T11:30:00Z', **extra))
text = '\n'.join(notify.digest_messages(day))
check('digest counts retries and rescues, and marks the rescued listing', 'Retries: 1, rescued 1' in text and '- **Retryco** - Intern (on retry)' in text, text)
check('no digest for a day without a round', notify.digest_messages('2026-01-01') == [])
for i in range(60):  # a long day splits between listings and repeats the group header
    with open(os.path.join(tmp, 'run_logs', llm_settings.run_name(day) + '.jsonl'), 'a') as f:
        f.write(json.dumps({'listing': 'Company%d - A fairly long role title number %d' % (i, i), 'keys': {'url': URL + 'x%d' % i, 'role': 'c%d|r|t' % i},
                            'status': 'APPLIED', 'reason': 'ok'}) + '\n')
import store  # noqa: E402,F401
store.refresh(force=True)
msgs = notify.digest_messages(day)
check('long digest is split', len(msgs) > 1 and all(len(m) <= 1900 for m in msgs) and 'continued' in msgs[1] and msgs[0].startswith('**Run'), [len(m) for m in msgs])
check('the run block is in the first message only', sum('**Run' in m for m in msgs) == 1)
sent.clear()
ok, n = notify.send_digest(day)
check('send_digest posts every message', ok and len(sent) == n == len(msgs))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
