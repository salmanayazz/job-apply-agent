#!/usr/bin/env python3
"""Self-test for roles.py with Pydantic AI's TestModel and FunctionModel: typed outputs, limits, timeouts, errors."""
import asyncio
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import roles  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)
from pydantic_ai.messages import ModelResponse, ToolCallPart  # noqa: E402
from pydantic_ai.models.function import FunctionModel  # noqa: E402
from pydantic_ai.models.test import TestModel  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


row = dict(company='Acme', title='SWE Intern', location='Toronto, ON', country='CANADA', url='https://x.test/j/1', uk='https://x.test/j/1',
           rk='acme|swe intern|toronto on', source='simplify')
task = roles.listing_task(row, '/tmp/run.jsonl', 'extra text')
check('task text', 'Company: Acme' in task and 'Run log file: /tmp/run.jsonl' in task and task.endswith('extra text'))
for r in roles.PROMPT_FILES:
    check('prompt file for %s exists' % r, len(roles.prompt_text(r)) > 200)
check('tool sets differ', [len(roles.tools.tools_for(r)) for r in ('screener', 'tailor', 'applicant')] == [1, 1, 8])
check('the answerer has no tools', len(roles.tools.tools_for('answerer')) == 0)

r = roles.run_role('screener', task, model=TestModel(call_tools=[], custom_output_args={'decision': 'reject', 'reason': 'Master only', 'grad_window': ''}))
check('screener typed output', r.ok and r.output.decision == 'reject' and r.output.reason == 'Master only', r)
r = roles.run_role('tailor', task, model=TestModel(call_tools=[], custom_output_args={'result': 'TAILORED', 'folder': '/f', 'validation': 'PASS'}))
check('tailor typed output', r.ok and r.output.result == 'TAILORED' and r.output.folder == '/f', r)
r = roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={
    'status': 'BLOCKED', 'reason': 'needs a fact', 'missing_fields': ['Hours per week']}))
check('applicant output with missing_fields', r.ok and r.output.status == 'BLOCKED' and r.output.missing_fields == ['Hours per week'], r)
r = roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'APPLIED', 'reason': 'ok'}))
check('missing_fields defaults to empty', r.ok and r.output.missing_fields == [] and r.output.fields_fixed == [])
r = roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x', 'cause': 'site'}))
check('cause is read for FAILED', r.ok and r.output.cause == 'site', r)
check('cause defaults to empty', roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x'})).output.cause == '')
r = roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x', 'cause': 'bug'}))
check('a bad cause is an error', not r.ok, r)
r = roles.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'MAYBE', 'reason': 'x'}))
check('a bad status is an error, not a result', not r.ok and r.error, r)


def looping(messages, info):
    return ModelResponse(parts=[ToolCallPart('shell', {'cmd': 'echo hi'})])


old = roles.LIMITS['tailor']
roles.LIMITS['tailor'] = (4, 60)
r = roles.run_role('tailor', task, model=FunctionModel(looping))
roles.LIMITS['tailor'] = old
check('request limit stops a looping agent', not r.ok and 'UsageLimitExceeded' in r.error, r)


async def slow(messages, info):
    await asyncio.sleep(5)
    return ModelResponse(parts=[ToolCallPart('shell', {'cmd': 'x'})])


r = roles.run_role('tailor', task, model=FunctionModel(slow), seconds=0.3)
check('wall-clock limit', not r.ok and 'timed out' in r.error and r.seconds < 3, r)


def boom(messages, info):
    raise RuntimeError('endpoint down')


r = roles.run_role('screener', task, model=FunctionModel(boom))
check('a model error is reported, not raised', not r.ok and 'endpoint down' in r.error, r)
def helper_output(role, args):
    """The typed output of a helper role (they run inside fill_page, so no run log is written here)."""
    try:
        return roles.build_agent(role, model=TestModel(call_tools=[], custom_output_args=args)).run_sync(task).output
    except Exception as e:
        return e


o = helper_output('answerer', {'answers': [{'ref': 'e1', 'action': 'set', 'value': 'x'}], 'problems': [{'label': 'Hours', 'kind': 'missing_fact'}]})
check('answerer typed output', getattr(o, 'answers', [None])[0].ref == 'e1' and o.problems[0].kind == 'missing_fact', o)
check('an answer action must be set, keep or skip', isinstance(helper_output('answerer', {'answers': [{'ref': 'e1', 'action': 'guess'}]}), Exception))
check('answerer limits per page', roles.LIMITS['answerer'] == (20, 150) and set(roles.LIMITS) == set(roles.PROMPT_FILES))
check('the applicant keeps the Settings context budget; a role without tools gets no history processor',
      roles.context_tokens('applicant') == roles.llm_settings.pipeline()['context_tokens'] and roles.history_kwargs('answerer') == {}
      and 'capabilities' in roles.history_kwargs('applicant') and not hasattr(roles, 'SUB_CONTEXT_TOKENS'))
_tl = roles.tools.tools_for('applicant')
_o = roles.overhead_tokens('applicant', _tl)
check('the overhead counts the prompt, the tool definitions and the output schema', _o > roles.history.text_tokens(roles.prompt_text('applicant')) + 500
      and roles.overhead_tokens('applicant', []) < _o, _o)
check('only the applicant keeps the newest decide_answers result', roles.tools.KEEP_LATEST == {'applicant': ('decide_answers',)})
check('the applicant\'s shell output is limited by its window', roles.tools.tools_for('applicant', 20000)[0].__name__ == 'shell')
check('wall clock above the 15 minute budget', roles.LIMITS['applicant'][1] > 15 * 60 and roles.LIMITS['applicant'][0] == 300)
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
