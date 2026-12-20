#!/usr/bin/env python3
"""Self-test for agents.py with Pydantic AI's TestModel and FunctionModel: typed outputs, limits, timeouts, errors."""
import asyncio
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import agents  # noqa: E402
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
task = agents.listing_task(row, 'extra text')
check('task text', 'Company: Acme' in task and 'Listing URL: https://x.test/j/1' in task and task.endswith('extra text'))
for r in agents.ROLES:
    check('prompt for %s: the shared rules, then its own' % r, agents.prompt_text(r).startswith('SHARED RULES') and len(agents.prompt_text(r)) > 1500)
names = {r: [t.__name__ for t in agents.tools_for(r)] for r in agents.ROLES}
check('no role has a shell, a file reader or the old desktop tools',
      not any(n in ('shell', 'view_image', 'screen_shot', 'screen_click', 'decide_answers') for v in names.values() for n in v), names)
check('the decider has no tools; the applicant never touches the page directly', names['decider'] == []
      and not set(names['applicant']) & {'click', 'click_at', 'type_text', 'goto', 'set_answer'}, names['applicant'])
check('only the navigator opens pages or types secrets', all(('goto' in v) == (r == 'navigator') and ('type_secret' in v) == (r == 'navigator') for r, v in names.items()))
check('only the filler sets answers', all(('set_answer' in v) == (r == 'filler') for r, v in names.items()))
check('the screener and the tailor have only their typed resume tools', names['screener'] == ['graduation_date'] and 'edit_copy' in names['tailor']
      and 'click' not in names['tailor'])

r = agents.run_role('screener', task, model=TestModel(call_tools=[], custom_output_args={'decision': 'reject', 'reason': 'Master only', 'grad_window': ''}))
check('screener typed output', r.ok and r.output.decision == 'reject' and r.output.reason == 'Master only', r)
r = agents.run_role('tailor', task, model=TestModel(call_tools=[], custom_output_args={'result': 'TAILORED', 'validation': 'PASS'}))
check('tailor typed output', r.ok and r.output.result == 'TAILORED' and r.output.validation == 'PASS', r)
r = agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={
    'status': 'BLOCKED', 'reason': 'needs a fact', 'missing_fields': ['Hours per week']}))
check('applicant output with missing_fields', r.ok and r.output.status == 'BLOCKED' and r.output.missing_fields == ['Hours per week'], r)
r = agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'APPLIED', 'reason': 'ok'}))
check('missing_fields and detail default to empty', r.ok and r.output.missing_fields == [] and r.output.fields_fixed == [] and r.output.detail == '')
r = agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x', 'cause': 'site'}))
check('cause is read for FAILED', r.ok and r.output.cause == 'site', r)
check('cause defaults to empty', agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x'})).output.cause == '')
r = agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'FAILED', 'reason': 'x', 'cause': 'bug'}))
check('a bad cause is an error', not r.ok, r)
r = agents.run_role('applicant', task, model=TestModel(call_tools=[], custom_output_args={'status': 'MAYBE', 'reason': 'x'}))
check('a bad status is an error, not a result', not r.ok and r.error, r)


def looping(messages, info):
    return ModelResponse(parts=[ToolCallPart('read_copy', {})])


old = agents.LIMITS['tailor']
agents.LIMITS['tailor'] = (4, 60, 100)
r = agents.run_role('tailor', task, model=FunctionModel(looping))
agents.LIMITS['tailor'] = old
check('request limit stops a looping agent', not r.ok and 'UsageLimitExceeded' in r.error, r)


async def slow(messages, info):
    await asyncio.sleep(5)
    return ModelResponse(parts=[ToolCallPart('read_copy', {})])


r = agents.run_role('tailor', task, model=FunctionModel(slow), seconds=0.3)
check('wall-clock limit', not r.ok and 'timed out' in r.error and r.seconds < 3, r)


def boom(messages, info):
    raise RuntimeError('endpoint down')


r = agents.run_role('screener', task, model=FunctionModel(boom))
check('a model error is reported, not raised', not r.ok and 'endpoint down' in r.error, r)
def helper_output(role, args):
    """The typed output of a helper role."""
    try:
        return agents.build_agent(role, model=TestModel(call_tools=[], custom_output_args=args)).run_sync(task, deps=agents.tools.Run(agents.tools.Listing(), role)).output
    except Exception as e:
        return e


o = helper_output('decider', {'answers': [{'id': 'e1', 'action': 'set', 'value': 'x', 'sure': False}], 'problems': [{'label': 'Hours', 'kind': 'missing_fact'}]})
check('decider typed output, with sure', getattr(o, 'answers', [None])[0].id == 'e1' and o.answers[0].sure is False and o.problems[0].kind == 'missing_fact', o)
check('an answer is sure unless it says otherwise', helper_output('decider', {'answers': [{'id': 'e1', 'action': 'keep'}]}).answers[0].sure is True)
check('an answer action must be set, keep or skip', isinstance(helper_output('decider', {'answers': [{'id': 'e1', 'action': 'guess'}]}), Exception))
o = helper_output('navigator', {'state': 'signin_rejected', 'url': 'https://x', 'notes': 'Invalid password'})
check('navigator typed output', getattr(o, 'state', '') == 'signin_rejected', o)
check('a navigator state outside the list is an error', isinstance(helper_output('navigator', {'state': 'maybe'}), Exception))
o = helper_output('scout', {'required': [{'id': 'e1', 'required': 'yes'}], 'new_questions': [{'label': 'Stars', 'kind': 'rating', 'where': 's1 10,10'}]})
check('scout typed output', getattr(o, 'required', [None])[0].id == 'e1' and o.new_questions[0].required == 'unknown' and o.last_page == 'unknown', o)
o = helper_output('filler', {'status': 'stopped', 'reason': 'signed out', 'skipped': [{'id': 'e2', 'why': 'no option'}]})
check('filler typed output', getattr(o, 'status', '') == 'stopped' and o.skipped[0].id == 'e2', o)
check('every role has limits; the decider has no tool calls', set(agents.LIMITS) == set(agents.ROLES) and agents.LIMITS['decider'][2] is None
      and all(agents.LIMITS[h][1] < agents.LIMITS['applicant'][1] for h in agents.HELPERS))
check('the applicant keeps the Settings context budget; a role without tools gets no history processor',
      agents.context_tokens('applicant') == agents.llm_settings.pipeline()['context_tokens'] and agents.history_kwargs('decider') == {}
      and 'capabilities' in agents.history_kwargs('applicant'))
_tl = agents.tools_for('applicant')
_o = agents.overhead_tokens('applicant', _tl)
check('the overhead counts the prompt, the tool definitions and the output schema', _o > agents.history.text_tokens(agents.prompt_text('applicant')) + 500
      and agents.overhead_tokens('applicant', []) < _o, _o)
check('the applicant keeps its newest page report in full', agents.KEEP_LATEST == {'applicant': ('fill_page', 'rule')})
check('the applicant\'s wall clock covers the tailor and the 15 minute clock', agents.LIMITS['applicant'][1] > agents.LIMITS['tailor'][1] + 15 * 60)
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
