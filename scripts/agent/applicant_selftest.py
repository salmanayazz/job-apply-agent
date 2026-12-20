#!/usr/bin/env python3
"""Self-test for applicant.py: one listing end to end with every agent played by a FunctionModel and the page by a fake
(selftest_page.FakePage): choose_resume (tailor, date, PDF, clock), fill_page (Simplify once, scout with a screenshot,
decider, code sets the sure answers, filler for the rest, check), rule, ask, the submit gate and PENDING record, navigate
sessions, and a retry. No browser, no network."""
import json
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='applicant_test_')
os.environ['JOB_APPS_RUN_LOGS'] = tmp + '/run_logs'
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
os.environ['JOB_APPS_SCRATCH'] = tmp + '/scratch'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import agents  # noqa: E402
    import applicant  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)
import agent_log  # noqa: E402
from selftest_page import FakePage  # noqa: E402
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart  # noqa: E402
from pydantic_ai.models.function import FunctionModel  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


ROW = dict(company='Acme', title='SWE Intern', location='Toronto, ON', country='CANADA', url='https://jobs.test/j/1', uk='https://jobs.test/j/1',
           rk='acme|swe intern|toronto on', source='simplify')
runs = []


def runner(argv, timeout):
    runs.append([os.path.basename(argv[1])] + argv[2:])
    name = os.path.basename(argv[1])
    if name == 'resume_variant.py':
        if '--on-or-before' in argv and argv[argv.index('--on-or-before') + 1] == 'Jan 2020':
            return 'NONE: no graduation date in the range Apr 2027 to Dec 2028 meets the posting (on or before Jan 2020)', '', 1
        return 'DATE: May 2028 (the default)\nPDF: /pf/resume_may2028.pdf', '', 0
    if name == 'resume_tailor.py':
        return 'NONE: no tailored resume for this listing', '', 3
    if name == 'record.py':
        return 'recorded PENDING', '', 0
    return '', '', 0


def output(info, **args):
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)])


def returns_of(messages):
    return [p.content for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]


def prompts_of(messages):
    return [p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart)]


seen = {r: [] for r in agents.HELPERS}


def recorder(role, fn):
    def model(messages, info):
        seen[role].append(messages)
        return fn(messages, info)
    return model


def nav(messages, info):
    goal = str(prompts_of(messages)[-1])
    clicks = [p.content for p in messages[-1].parts if isinstance(p, ToolReturnPart) and p.tool_name == 'click']
    wants = 'approved Submit' in goal or 'try Submit' in goal
    if wants and not clicks:
        return ModelResponse(parts=[ToolCallPart('click', {'ref': 'e91'})])
    if 'approved Submit' in goal:
        return output(info, state='submitted', url='https://x/thanks', notes='Thank you for applying')
    return output(info, state='done', url='https://boards.greenhouse.io/acme/jobs/1/apply', notes=' '.join(clicks) or 'on the form')


def tailor(messages, info):
    return output(info, result='TAILORED', validation='PASS fill 97%', why='backend')


def scout(messages, info):
    return output(info, required=[{'id': 'e6', 'required': 'yes'}], seen=[], last_page='yes', notes='one page form',
                  new_questions=[{'label': 'Rate your Python', 'kind': 'star rating', 'where': 's1 at 300,640', 'options': ['1', '2', '3', '4', '5']}])


ANSWERS = [
    {'id': 'e1', 'label': 'Phone', 'action': 'set', 'value': '604-555-0100', 'why': 'profile'},
    {'id': 'e2', 'label': 'Country', 'action': 'set', 'value': 'Canada', 'why': 'listing'},
    {'id': 'e3', 'label': 'Resume', 'action': 'set', 'value': '/pf/resume_may2028.pdf', 'why': 'rule'},
    {'id': 'e4', 'label': 'Nickname', 'action': 'skip'},
    {'id': 'g:e10', 'label': 'Authorized to work in Canada', 'action': 'set', 'value': 'Yes', 'why': 'listing', 'sure': False},
    {'id': 'e5', 'label': 'Province', 'action': 'set', 'value': 'British Columbia', 'why': 'profile'},
    {'id': 'e6', 'label': 'City', 'action': 'set', 'value': 'Vancouver', 'why': 'profile'},
    {'id': 'g:e20', 'label': 'Open to relocation', 'action': 'skip'},
    {'id': 'v1', 'label': 'Rate your Python', 'action': 'set', 'value': '4', 'why': 'rule'},
]


def decider(messages, info):
    return output(info, answers=ANSWERS, problems=[])


page = FakePage()
page.broken.add('e1')  # code's command does nothing on this field; the filler fixes it


def filler(messages, info):
    rets = returns_of(messages)
    if not rets:
        page.broken.discard('e1')  # (the filler found the way in)
        return ModelResponse(parts=[ToolCallPart('set_answer', {'question': 'e1'}), ToolCallPart('type_into', {'question': 'e2', 'text': 'Mexico'})])
    return output(info, status='done', set=['e1'], skipped=[{'id': 'v1', 'why': 'stars not found'}])


HELPERS = {'navigator': FunctionModel(recorder('navigator', nav)), 'tailor': FunctionModel(recorder('tailor', tailor)),
           'scout': FunctionModel(recorder('scout', scout)), 'decider': FunctionModel(recorder('decider', decider)),
           'filler': FunctionModel(recorder('filler', filler))}


def run(steps, page=page, helpers=HELPERS, variant='', final=None):
    """Run the applicant making the given tool calls in turn; returns (Result, the tool returns)."""
    got = []

    def parent(messages, info):
        rets = returns_of(messages)
        got[:] = rets
        if len(rets) < len(steps):
            tool, args = steps[len(rets)]
            return ModelResponse(parts=[ToolCallPart(tool, args)])
        return output(info, **(final or {'status': 'APPLIED', 'reason': 'confirmation seen'}))
    r = agents.run_role('applicant', agents.listing_task(ROW), model=FunctionModel(parent), variant=variant, helpers=helpers,
                        browser=page.browser, runner=runner, row=ROW, run_log=tmp + '/run.jsonl')
    return r, got


steps = [('navigate', {'goal': 'open the listing and reach the apply page'}),
         ('fill_page', {}),
         ('choose_resume', {}),
         ('fill_page', {}),
         ('submit', {}),
         ('rule', {'rulings': [{'question': 'g:e10', 'action': 'accept'}, {'question': 'v1', 'action': 'skip'}]}),
         ('fill_page', {'notes': 'second look'}),
         ('ask', {'session': 'decider-1', 'message': 'why Vancouver?'}),
         ('submit', {}),
         ('navigate', {'goal': 'try Submit again'})]
r, got = run(steps)
check('the run finishes with the applicant\'s output', r.ok and r.output.status == 'APPLIED', r.error)
check('the navigator gets the listing on its first goal and keeps its conversation', 'Listing URL: https://jobs.test/j/1' in str(prompts_of(seen['navigator'][0])[0])
      and len(seen['navigator']) >= 3 and 'Listing URL' not in str(prompts_of(seen['navigator'][-1])[-1]), [prompts_of(m)[-1] for m in seen['navigator']])
check('fill_page refuses before the resume is chosen', got[1].startswith('refused: call choose_resume first'), got[1])
check('choose_resume names the date, runs the tailor once, falls back to the plain PDF and starts the clock',
      'graduation date: May 2028' in got[2] and 'tailor: TAILORED' in got[2] and 'plain resume for that date (resume_may2028.pdf)' in got[2]
      and 'of 15 minutes used' in got[2] and len(seen['tailor']) == 1, got[2])
rep = got[3]
check('Simplify runs once per page, before anything is set', [c[0] for c in page.commands].count('simplify_autofill') == 1, page.simplify)
sc = prompts_of(seen['scout'][0])[0]
check('the scout gets the questions as marked data and a screenshot', isinstance(sc, list) and '<<QUESTIONS>>' in sc[0] and hasattr(sc[1], 'media_type'), type(sc))
dmsg = str(prompts_of(seen['decider'][0])[0])
check('the decider gets the scout\'s required change and the new question', '"id": "e6", "label": "City", "type": "combobox", "required": true' in dmsg
      and '"id": "v1"' in dmsg and 'star rating' in dmsg, dmsg[dmsg.find('<<QUESTIONS>>'):][:600])
check('an unsure answer is not set (only after the ruling) and is listed for a ruling', 'UNSURE' in rep and '[g:e10]' in rep and 'NOT SHOWN' not in rep
      and page.acts('check').count(['check', '--ref', 'e10']) == 1, (rep, page.acts('check')))
check('code set the sure answers', page.find('e2')['value'] == 'Canada' and page.find('e5')['value'] == 'British Columbia' and page.find('e3')['value'] == 'resume_may2028.pdf')
fmsg = str(prompts_of(seen['filler'][0])[0])
check('the filler gets only what code could not set: the stuck field and the screenshot-only question',
      'e1 | Phone' in fmsg and 'v1 | Rate your Python' in fmsg and 'e2 |' not in fmsg and 'e5 |' not in fmsg, fmsg)
frets = returns_of(seen['filler'][-1])
check('the filler\'s brief limits it: the stuck field is set, another value is refused', 'type ok' in frets[0] and frets[1].startswith('refused'), frets)
check('the report shows the filler\'s skip, the file slot, the scout\'s guess and the sessions', 'filler skipped v1' in rep and "file slot 'Resume': shows resume_may2028.pdf" in rep
      and 'last page yes' in rep and 'scout-1' in rep and 'decider-1' in rep and 'filler-1' in rep, rep)
check('submit is refused while an unsure answer is open', got[4].startswith('refused: not ready to submit') and 'unsure' in got[4], got[4])
check('rule applies the accepted answer and the skip', 'UNSURE' not in got[5] and page.find('e10')['options'][0]['selected'] is True, got[5])
check('fill_page on the same page does not run Simplify again', page.simplify == 1, page.simplify)
check('ask continues the decider\'s session (its earlier messages come along)', len(seen['decider']) == 3 and 'why Vancouver?' in str(prompts_of(seen['decider'][-1])[-1])
      and len(seen['decider'][-1]) > len(seen['decider'][0]), len(seen['decider'][-1]))
check('submit writes the PENDING record, then the navigator may press Submit',
      ['record.py', 'write', 'PENDING', '--url-key', 'https://jobs.test/j/1', '--role-key', 'acme|swe intern|toronto on', '--reason', 'submitting'] in runs
      and '"state": "submitted"' in got[8] and 'e91' in page.clicked, (got[8], page.clicked))
check('after the submit the approval is withdrawn again: the next Submit click is refused', 'REFUSED' in got[9] and page.clicked.count('e91') == 1, got[9])
check('the helpers\' requests count in the run', r.requests > len(steps), r.requests)
events = open(agent_log.log_path(*r.log.split('/')), encoding='utf-8').read()
check('one run log holds every helper, tagged', all('[%s]' % x in events for x in ('navigator', 'tailor', 'scout', 'decider', 'filler')), events[:200])

# no date fits the posting
r, got = run([('choose_resume', {'on_or_before': 'Jan 2020'})], page=FakePage(), final={'status': 'INELIGIBLE', 'reason': 'graduation'})
check('no graduation date fits: the applicant is told it is INELIGIBLE, and no tailor runs', 'INELIGIBLE' in got[0] and len(seen['tailor']) == 1, got[0])

# a retry skips the tailor and uses the retry model for the helpers too
used = []
agents.llm.model_for = lambda role, variant='': (used.append((role, variant)), (HELPERS[role], None))[1]
r, got = run([('choose_resume', {}), ('navigate', {'goal': 'x'})], page=FakePage(), helpers={}, variant='retry')
check('a retry skips the tailor and runs its helpers on the retry model', 'skipped on the second try' in got[0] and ('navigator', 'retry') in used
      and not any(x[0] == 'tailor' for x in used), (got[0], used))
del agents.llm.model_for

# a helper failing or running out of time is a result for the applicant, not a crash


def boom(messages, info):
    raise RuntimeError('endpoint down')


r, got = run([('choose_resume', {}), ('fill_page', {})], page=FakePage(), helpers=dict(HELPERS, decider=FunctionModel(boom), scout=FunctionModel(boom)))
check('a failing scout is noted and the code\'s questions are used; a failing decider is reported', r.ok and 'fill_page (decider) FAILED: RuntimeError: endpoint down' in got[1], got[1])
L = agents.tools.Listing(deadline=1)
import asyncio  # noqa: E402
try:
    asyncio.run(agents.run_helper(L, 'decider', 'x'))
    check('a helper with no time left is not run', False)
except agents.OutOfBudget as e:
    check('a helper with no time left is not run', 'out of time' in str(e))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
