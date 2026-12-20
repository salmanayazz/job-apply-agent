#!/usr/bin/env python3
"""Self-test for agent_log.py: events, scrubbing, retention, stale detection, and a logged run_role run (FunctionModel)."""
import json
import os
import sys
import tempfile
import time
tmp = tempfile.mkdtemp(prefix='agent_log_test_')
for k, v in (('JOB_APPS_RUN_LOGS', 'run_logs'), ('JOB_APPS_SECRETS_DIR', 'keys'), ('JOB_APPS_DATA_DIR', 'data'),
             ('JOB_APPS_PORTFOLIO', 'portfolio'), ('JOB_APPS_CACHE', 'cache')):
    os.environ[k] = os.path.join(tmp, v)
    os.makedirs(os.environ[k], exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import agent_log  # noqa: E402
import jsonfile  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


class Done:  # stands in for agents.Result
    def __init__(self, output=None, error=''):
        self.output, self.error, self.requests, self.tool_calls, self.seconds = output, error, 3, 2, 1.26


task = 'Company: Acme\nRole: SWE Intern\nURL key: https://x.test/j/1\nSource: simplify'
check('listing from the task', agent_log.listing_of(task) == ('Acme - SWE Intern', 'https://x.test/j/1'))
check('no listing in a plain task', agent_log.listing_of('hello') == ('', ''))

# writing: events come out in order, one JSON per line, flushed as they happen
rl = agent_log.RunLog('screener', task, 'm1')
rl.event('model_text', text='hi')
lines = jsonfile.read_jsonl(rl.path)
check('start and a live event are on disk before the end', [e['kind'] for e in lines] == ['start', 'model_text'] and lines[0]['model'] == 'm1'
      and lines[0]['listing'] == 'Acme - SWE Intern' and lines[0]['t'].endswith('Z'), lines)
check('status is running', agent_log.role_status('screener')['status'] == 'running' and agent_log.role_status('screener')['listing'] == 'Acme - SWE Intern')
rl.end(Done(error='boom'))
st = agent_log.role_status('screener')
check('status is idle after the end, with the last result', st['status'] == 'idle' and st['last_ok'] is False, st)
check('events after N, and done', agent_log.events('screener', rl.id, 2)['events'][-1]['error'] == 'boom' and agent_log.events('screener', rl.id)['done'])
partial = os.path.join(agent_log.role_dir('screener'), '20200101T000000Z_x.jsonl')
open(partial, 'w').write('{"kind": "start"}\n{"kind": "mod')
check('a half-written last line is not returned', agent_log.events('screener', '20200101T000000Z_x')['next'] == 1)

# redaction
os.makedirs(config.SECRETS_DIR, exist_ok=True)
import llm_settings  # noqa: E402
llm_settings.set_key('sk-test-secret-key-12345')
hook = 'https://discord.com/api/webhooks/123456789/abcDEF_token-xyz'
s = agent_log.scrub('key sk-test-secret-key-12345 and %s here' % hook)
check('API key and webhook URL are scrubbed', 'sk-test' not in s and 'webhooks' not in s and s.count('[redacted]') + s.count('[secret]') == 2, s)
check('a one-time-code result loses codes and links', agent_log.scrub('{"code": "483920", "age_min": 0.4} https://a.test/verify?t=9', True).count('483920') == 0
      and 'verify' not in agent_log.scrub('see https://a.test/verify?t=9', True))
c = agent_log.scrub_cmd('cdp_act.py type --label "Password" --value hunter2 --nth 0')
check('a --value after a password label is scrubbed', 'hunter2' not in c and '--nth 0' in c, c)
check('other --value is kept', agent_log.scrub_cmd('cdp_act.py type --label "Phone" --value 555') == 'cdp_act.py type --label "Phone" --value 555')
check('long text is trimmed', len(agent_log.trim('x' * 5000)) < 2100)

# retention: the newest KEEP-1 stay when a run starts
d = agent_log.role_dir('tailor')
os.makedirs(d, exist_ok=True)
for i in range(agent_log.KEEP + 20):
    open(os.path.join(d, '2020%04dT000000Z_old.jsonl' % i), 'w').write('{}\n')
r2 = agent_log.RunLog('tailor', task, 'm')
names = [n for n in os.listdir(d) if n.endswith('.jsonl')]
check('retention keeps the newest %d logs' % agent_log.KEEP, len(names) == agent_log.KEEP and os.path.basename(r2.path) in names
      and '20200000T000000Z_old.jsonl' not in names, len(names))
r2.end(Done(error='x'))

# stale: running, but the log has not been written for 20 minutes (or its file is gone)
r3 = agent_log.RunLog('applicant', task, 'm')
check('fresh run is running', agent_log.role_status('applicant')['status'] == 'running')
old = time.time() - 21 * 60
os.utime(r3.path, (old, old))
check('an old unfinished log is stale', agent_log.role_status('applicant')['status'] == 'stale')
check('a stale run is not "running" in the overview', agent_log.overview()['roles']['applicant']['status'] == 'stale' and not agent_log.overview()['running'])
check('unfinished run is listed as unfinished', agent_log.runs('applicant')[0]['state'] == 'unfinished')

# ids: nothing but our own file names
for bad in ('../current', 'current', '..', '20260101T000000Z_a/../../x', '20260101T000000Z_A', ''):
    try:
        agent_log.log_path('tailor', bad)
        check('bad id refused: %r' % bad, False)
    except ValueError:
        check('bad id refused: %r' % bad, True)
try:
    agent_log.log_path('nobody', '20260101T000000Z_a')
    check('unknown role refused', False)
except ValueError:
    check('unknown role refused', True)

# pipeline.log: appended, scrubbed, rotated
agent_log.append_pipeline('one ' + hook)
agent_log.append_pipeline('two')
check('pipeline log tail', agent_log.pipeline_tail(5) == ['one [redacted]', 'two'], agent_log.pipeline_tail(5))
agent_log.PIPELINE_MAX = 10
agent_log.append_pipeline('three')
check('pipeline log rotates, keeping one old file', os.path.exists(agent_log.pipeline_log_path() + '.1') and agent_log.pipeline_tail(5) == ['three'])
agent_log.PIPELINE_MAX = 2 * 1024 * 1024

# a real run_role run: start, model text, tool calls, results, end
try:
    import agents  # noqa: E402
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart  # noqa: E402
    from pydantic_ai.models.function import FunctionModel  # noqa: E402
except ImportError:
    print('SKIP run_role part: pydantic-ai is not installed')
else:
    step = [0]

    def model(messages, info):
        step[0] += 1
        if step[0] == 1:
            return ModelResponse(parts=[TextPart('Checking.'), ToolCallPart('wait_for_text', {'text': 'hello-from-tool', 'seconds': 2})])
        if step[0] == 2:
            return ModelResponse(parts=[ToolCallPart('email_code', {})])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'status': 'APPLIED', 'reason': 'fine'})])

    r = agents.run_role('applicant', task, model=FunctionModel(lambda m, i: ModelResponse(parts=[ToolCallPart(i.output_tools[0].name, {'status': 'APPLIED', 'reason': 'fine'})])))
    check('run_role returns its log reference', r.ok and r.log.startswith('applicant/'), r)

    def model(messages, info, _m=model):
        out = _m(messages, info)
        if step[0] >= 3:
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'state': 'done', 'notes': 'fine'})])
        return out
    browser = lambda script, argv, timeout: (0, 'waited for %s' % argv[2])  # noqa: E731
    runner = lambda argv, timeout: ('[{"code": "998877", "age_min": 0.2}]', '', 0)  # noqa: E731
    r = agents.run_role('navigator', task, model=FunctionModel(model), browser=browser, runner=runner)
    ev = jsonfile.read_jsonl(os.path.join(agent_log.role_dir('navigator'), r.log.split('/')[1] + '.jsonl'))
    kinds = [e['kind'] for e in ev]
    check('events: start, text, calls, results, end', r.ok and kinds[0] == 'start' and kinds[-1] == 'end' and kinds.count('tool_call') >= 3
          and 'model_text' in kinds and kinds.count('tool_result') >= 2, (r.error, kinds))
    calls = [e for e in ev if e['kind'] == 'tool_call' and e['name'] == 'wait_for_text']
    check('tool call args are logged', calls and calls[0]['args']['text'] == 'hello-from-tool', calls)
    outs = [e['text'] for e in ev if e['kind'] == 'tool_result']
    check('tool results are logged', any('hello-from-tool' in t for t in outs), outs)
    check('an email_code result has its code removed', not any('998877' in t for t in outs), outs)
    end = ev[-1]
    check('end carries the typed output and counts', end['ok'] and end['output']['state'] == 'done' and end['requests'] == 3, end)
    check('status idle and ok after the run', agent_log.role_status('applicant')['status'] == 'idle' and agent_log.role_status('applicant')['last_ok'])
    r = agents.run_role('applicant', task, model=FunctionModel(lambda m, i: (_ for _ in ()).throw(RuntimeError('endpoint down'))))
    last = jsonfile.read_jsonl(os.path.join(agent_log.role_dir('applicant'), r.log.split('/')[1] + '.jsonl'))[-1]
    check('a failed run ends with its error', not r.ok and last['kind'] == 'end' and not last['ok'] and 'endpoint down' in last['error'], last)

print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
