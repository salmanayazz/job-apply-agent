#!/usr/bin/env python3
"""Self-test for llm_settings.py. Temp folders only."""
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='llm_settings_test_')
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
os.environ['JOB_APPS_SECRETS_DIR'] = tmp + '/secrets'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import llm_settings as s  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
    except s.Err:
        return True
    return False


check('defaults', s.provider()['provider'] == 'anthropic' and s.role('applicant')['model'] == '' and s.pipeline()['paused'] is False)
s.set_provider(provider='openai-compatible', base_url='http://localhost:8000/v1')
check('set provider', s.provider() == {'provider': 'openai-compatible', 'base_url': 'http://localhost:8000/v1'}, s.provider())
s.set_role('applicant', model='qwen', effort='high')
r = s.role('applicant')
check('set role', r['model'] == 'qwen' and r['effort'] == 'high', r)
check('other roles untouched', s.role('tailor')['model'] == '')
check('bad provider', raises(s.set_provider, provider='nope'))
check('role has no provider field', raises(s.set_role, 'tailor', provider='openai'))
check('bad effort', raises(s.set_role, 'tailor', effort='extreme'))
check('bad url', raises(s.set_provider, base_url='ftp://x'))
check('bad role', raises(s.role, 'boss'))
s.set_pipeline(paused='true', preferences='no defence', digest_hour=20)
p = s.pipeline()
import json as _j  # noqa: E402
_d = _j.load(open(s.PATH)); _d['pipeline']['max_applications_per_day'] = 9; _j.dump(_d, open(s.PATH, 'w'))
check('pipeline (an old cap in the file is ignored)', 'max_applications_per_day' not in p and 'max_applications_per_day' not in s.pipeline() and p['paused'] is True and p['preferences'] == 'no defence' and p['digest_hour'] == 20, p)
s.set_pipeline(poll={'discord': 15})
s.set_pipeline(**{'poll.linkedin': '120'})
check('poll minutes', s.poll_minutes('discord') == 15 and s.poll_minutes('linkedin') == 120 and s.poll_minutes('simplify') == s.DEFAULT_POLL_MINUTES)
check('bad number', raises(s.set_pipeline, digest_hour=30) and raises(s.set_pipeline, poll={'x': 0}))
s.set_pipeline(timezone='America/Vancouver')
check('a real zone is accepted', s.pipeline()['timezone'] == 'America/Vancouver')
s.set_pipeline(timezone='Etc/GMT+8')  # a fixed UTC-8 zone: no daylight saving to change the answer
check('timezone: run log named by the UTC instant of local midnight', s.run_name('2026-12-13') == '2026-12-13T08-00-00Z' and s.run_name('2026-07-13') == '2026-07-13T08-00-00Z', s.run_name('2026-12-13'))
s.set_pipeline(timezone='Asia/Tokyo')
check('timezone east of UTC starts the day the evening before (UTC)', s.run_name('2026-12-13') == '2026-12-12T15-00-00Z', s.run_name('2026-12-13'))
check('today is a local date', len(s.today()) == 10 and s.local_now().tzinfo is not None)
check('bad timezone', raises(s.set_pipeline, timezone='Mars/Base'))
s.set_pipeline(timezone='')
check('empty timezone is the system one', s.run_name('2026-12-13').endswith('Z') and s.today() == s.local_now().strftime('%Y-%m-%d'))
check('unknown setting', raises(s.set_pipeline, nothing=1))
check('key unset', not s.key_set() and s.key_value() == '')
s.set_key('sk-secret-123')
check('key set', s.key_set() and s.key_value() == 'sk-secret-123')
dump = s.as_json()
check('json has no key value', 'sk-secret-123' not in str(dump) and dump['provider']['key_set'] is True and 'key_set' not in dump['roles']['applicant'])
check('key file written', os.path.exists(s.KEYS_FILE) and 'LLM_API_KEY=sk-secret-123' in open(s.KEYS_FILE).read())
check('empty key refused', raises(s.set_key, '') and raises(s.set_key, 'a\nb'))
s.apply({'provider': {'provider': 'gemini', 'api_key': 'k2'}, 'roles': {'screener': {'model': 'm1', 'key_name': 'old', 'provider': 'x'}},
         'pipeline': {'paused': False}})
check('apply with key, old fields ignored', s.provider()['provider'] == 'gemini' and s.role('screener')['model'] == 'm1' and s.key_value() == 'k2'
      and s.pipeline()['paused'] is False)
check('retry defaults to off', s.retry() == {'model': '', 'effort': 'off', 'all': False} and s.as_json()['retry'] == s.retry())
s.set_retry(model='big', effort='high', all='true')
check('set retry', s.retry() == {'model': 'big', 'effort': 'high', 'all': True} and s.role('applicant', 'retry') == {'model': 'big', 'effort': 'high'}
      and s.role('applicant')['model'] != 'big', s.retry())
check('retry is validated', raises(s.set_retry, effort='extreme') and raises(s.set_retry, nothing=1) and raises(s.role, 'tailor', 'retry')
      and raises(s.role, 'applicant', 'other'))
s.apply({'retry': {'model': '', 'all': False, 'junk': 1}})
check('apply sets retry (empty model = off), unknown fields ignored', s.retry()['model'] == '' and s.retry()['all'] is False and s.retry()['effort'] == 'high')
_d = _j.load(open(s.PATH)); _d.pop('retry'); _j.dump(_d, open(s.PATH, 'w'))
check('a settings file from before retries works', s.retry() == s.DEFAULT_RETRY and s.role('applicant')['model'] == 'qwen')
s.apply({'roles': {'applicant': {'model': 'big-a', 'effort': 'low'}}})
check('the decider follows the applicant until set', s.role('decider') == {'model': 'big-a', 'effort': 'low'}, s.role('decider'))
s.set_role('decider', model='small-d')
check('the helper can have its own model, keeping the applicant\'s effort', s.role('decider') == {'model': 'small-d', 'effort': 'low'}, s.role('decider'))
s.apply({'roles': {'decider': {'model': 'big-b', 'effort': 'low'}, 'applicant': {'model': 'big-b'}}})
check('a helper set to a value keeps it, even equal to the applicant\'s', _j.load(open(s.PATH))['roles']['decider'] == {'model': 'big-b', 'effort': 'low'})
s.apply({'roles': {'decider': {'model': '', 'effort': ''}}})
check('an empty helper field follows the applicant again', s.role('decider') == s.role('applicant') and not _j.load(open(s.PATH))['roles'].get('decider'), _j.load(open(s.PATH))['roles'])
check('the UI gets a following helper as empty fields, and the other roles as they are', s.as_json()['roles']['decider'] == {'model': '', 'effort': ''}
      and s.as_json()['roles']['applicant']['model'] == 'big-b')
# the UI shows the helper empty (following) and posts it back untouched when the applicant is changed A -> B
s.apply({'roles': {'applicant': {'model': 'model-A', 'effort': 'low'}, 'decider': {'model': '', 'effort': ''}}})
s.apply({'roles': {'applicant': {'model': 'model-B', 'effort': 'high'}, 'decider': {'model': '', 'effort': ''}}})
check('changing the applicant A -> B with the helper untouched moves the helper to B', s.role('decider') == {'model': 'model-B', 'effort': 'high'}, s.role('decider'))
s.apply({'roles': {'applicant': {'model': 'model-B', 'effort': 'high'}, 'decider': {'model': 'small-d', 'effort': ''}}})
check('a helper with its own model and a following effort', s.role('decider') == {'model': 'small-d', 'effort': 'high'}, s.role('decider'))
s.apply({'roles': {'decider': {'model': '', 'effort': ''}}})
check('the roles the UI shows', list(s.as_json()['roles']) == ['screener', 'tailor', 'applicant', 'navigator', 'scout', 'decider', 'filler'])
# a settings file or page that names a role this version does not have
_d = _j.load(open(s.PATH)); _d['roles']['oldrole'] = {'model': 'old-d', 'effort': 'low'}; _j.dump(_d, open(s.PATH, 'w'))
check('an unknown role in the file is ignored silently', 'oldrole' not in s.as_json()['roles'] and s.role('decider') == s.role('applicant') and raises(s.role, 'oldrole'))
s.apply({'roles': {'oldrole': {'model': 'x', 'effort': 'low'}, 'applicant': {'model': 'model-B', 'effort': 'high'}}})
check('an unknown role posted by a page is ignored', s.role('applicant')['model'] == 'model-B' and 'oldrole' not in s.as_json()['roles'])
check('the UI is told which roles are helpers', s.as_json()['helper_roles'] == ['navigator', 'scout', 'decider', 'filler'])
_d = _j.load(open(s.PATH)); _d['roles']['answerer'] = {'model': 'old-answerer', 'effort': 'medium'}; _j.dump(_d, open(s.PATH, 'w'))
check('a saved answerer role is read as the decider', s.role('decider') == {'model': 'old-answerer', 'effort': 'medium'}, s.role('decider'))
s.set_role('decider', effort='high')
check('changing the decider moves the old answerer fields to it', s.role('decider') == {'model': 'old-answerer', 'effort': 'high'}
      and 'answerer' not in _j.load(open(s.PATH))['roles'], _j.load(open(s.PATH))['roles'])
s.set_role('decider', model='', effort='')
s.set_retry(model='big', effort='high')
check('the helper has the retry variant too', s.role('decider', 'retry') == {'model': 'big', 'effort': 'high'} and raises(s.role, 'screener', 'retry'))
check('context_tokens defaults to 200000', s.pipeline()['context_tokens'] == 200000)
s.set_pipeline(context_tokens='150000')
check('context_tokens is set and bounded', s.pipeline()['context_tokens'] == 150000 and raises(s.set_pipeline, context_tokens=100)
      and raises(s.set_pipeline, context_tokens='lots') and raises(s.set_pipeline, context_tokens=5000000))
s.set_pipeline(context_tokens='')
check('an empty context_tokens field means the default, not an error', s.pipeline()['context_tokens'] == s.DEFAULT_PIPELINE['context_tokens'])
check('atomic file is json', __import__('json').load(open(s.PATH))['roles']['screener']['model'] == 'm1')
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
