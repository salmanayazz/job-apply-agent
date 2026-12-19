#!/usr/bin/env python3
"""Self-test for fill_page.py: the answerer's answers reach the driver, a value the page does not show goes back to the
driver and then becomes a problem, and the report is short. The page, the answerer and the driver are fakes (a fake
runner that prints what cdp_dom.py --json and cdp_act.py dropdown --list print, and FunctionModels): no network, no browser."""
import json
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='fill_page_test_')
os.environ['JOB_APPS_RUN_LOGS'] = tmp + '/run_logs'
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import roles  # noqa: E402
    import fill_page  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart  # noqa: E402
from pydantic_ai.models.function import FunctionModel  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def opt(ref, text, selected=False):
    return {'ref': ref, 'text': text, 'selected': selected}


def question(ref, label, type_='text', required=False, filled=False, value='', options=(), **extra):
    """A question as `cdp_dom.py --json --answers` prints it."""
    return dict({'ref': ref, 'label': label, 'type': type_, 'required': required, 'filled': filled, 'invalid': False,
                 'value': value, 'options': list(options)}, **extra)


class FakePage:
    """A form with a text box, a dropdown and a combobox that list nothing, a file slot, a radio group, a native select,
    a row of buttons that shows no selected state, a trap field and an optional box."""

    def __init__(self):
        self.q = [
            question('e1', 'Phone', required=True, filled=True, value='000'),
            question('e2', 'Country', 'dropdown', required=True),
            question('e3', 'Resume', 'file', required=True),
            question('e4', 'Nickname'),
            question('', 'Authorized to work in Canada', 'radio', required=True, options=[opt('e10', 'Yes'), opt('e11', 'No')]),
            question('e5', 'Province', 'select', required=True, options=[opt('', 'Alberta'), opt('', 'British Columbia')]),
            question('e6', 'City', 'combobox'),
            question('', 'Open to relocation', 'buttons', options=[opt('e20', 'Yes', None), opt('e21', 'No', None)], value='(selected state not shown)'),
            question('e7', 'Leave empty (robots only)', trap=True),
        ]
        self.listing = {'e2': {'n': 3, 'options': ['Canada', 'United States', 'Other'], 'left_open': True},
                        'e6': {'n': 80, 'options': ['Toronto', 'Vancouver'], 'left_open': False}}
        self.commands, self.errors = [], None

    def find(self, ref):
        return next(q for q in self.q if q['ref'] == ref or any(o['ref'] == ref for o in q['options']))

    def set(self, ref, value, option_refs=()):
        q = self.find(ref)
        if q['type'] == 'buttons':  # the page shows no state for these
            return
        if q['options']:  # a choice: select the options whose text is the value
            picks = value.splitlines()
            for o in q['options']:
                o['selected'] = o['text'] in picks
            q['filled'] = bool(picks)
            q['value'] = ', '.join(picks)
        else:
            q.update(value=value, filled=bool(value))

    def rename(self, old, new):  # the page is drawn again: the control gets a new ref
        self.find(old)['ref'] = new

    def dom(self, argv):
        if self.errors:
            return json.dumps({'error': self.errors}), '', 2
        return json.dumps({'url': 'https://x.test/apply', 'title': 'Apply', 'questions': self.q, 'actions': [], 'errors': [], 'captcha': []}), '', 0

    def runner(self, argv, timeout=120):
        self.commands.append(argv)
        script = os.path.basename(argv[1])
        if script == 'cdp_dom.py':
            return self.dom(argv)
        if script == 'cdp_act.py' and 'dropdown' in argv and '--list' in argv:
            d = self.listing[argv[argv.index('--ref') + 1]]
            opts = [{'ref': 'e%d' % (900 + i), 'text': t} for i, t in enumerate(d['options'])]
            body = {'n': d['n'], 'options': opts, 'left_open': d['left_open']}
            return 'dropdown button \'Country\' currently shows \'\'\n' + json.dumps(body) + '\n-> https://x.test/apply | Apply | tabs=1', '', 0
        return '', '', 0


def prompt_of(messages):
    return next(p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart))


def answer_call(info, answers, problems=()):
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'answers': answers, 'problems': list(problems)})])


def run(page, answerer, driver, seconds=None):
    """Run the applicant with a navigator that calls fill_page once and returns its report as the reason."""
    seen = {}

    def navigator(messages, info):
        ret = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if not ret:
            return ModelResponse(parts=[ToolCallPart('fill_page', {'graduation_date': 'May 2028', 'resume_pdf': '/pf/resume_may2028.pdf'})])
        seen['report'] = ret[-1].content
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'status': 'APPLIED', 'reason': 'x'})])
    row = dict(company='Acme', title='Intern', location='Toronto', country='CANADA', url='https://x.test/j/1')
    r = roles.run_role('applicant', roles.listing_task(row, '/tmp/run.jsonl'), model=FunctionModel(navigator), seconds=seconds, row=row,
                       helpers={'answerer': FunctionModel(answerer), 'driver': FunctionModel(driver)}, runner=page.runner)
    return r, seen.get('report', '')


ANSWERS = [
    {'ref': 'e1', 'label': 'Phone', 'action': 'set', 'value': '604-555-0100', 'why': 'profile'},
    {'ref': 'e2', 'label': 'Country', 'action': 'set', 'value': 'Canada', 'why': 'listing'},
    {'ref': 'e3', 'label': 'Resume', 'action': 'set', 'value': '/pf/resume_may2028.pdf', 'why': 'navigator'},
    {'ref': 'e4', 'label': 'Nickname', 'action': 'skip', 'why': 'optional'},
    {'ref': 'g:e10', 'label': 'Authorized to work in Canada', 'action': 'set', 'value': 'Yes', 'why': 'listing'},
    {'ref': 'e5', 'label': 'Province', 'action': 'set', 'value': 'British Columbia', 'why': 'profile'},
    {'ref': 'g:e20', 'label': 'Open to relocation', 'action': 'set', 'value': 'Yes', 'why': 'rule'},
    {'ref': 'e999', 'label': 'Gone', 'action': 'set', 'value': 'x', 'why': 'made up'},
]
PROBLEMS = [{'label': 'Hours per week', 'kind': 'missing_fact', 'detail': 'not in profile'}]


def set_rows(page, rows, skip=(), rename=None):
    """What a working driver does: set each row on the page. Returns the driver's results."""
    out = []
    for row in rows:
        if row['ref'] in skip:
            out.append({'ref': row['ref'], 'status': 'failed', 'note': 'option not taken'})
            continue
        ref = row['ref']
        if ref.startswith('g:'):
            ref = row['option_refs'][0] if row['option_refs'] else ref[2:]
        page.set(ref, row['set_to'] if row['type'] != 'file' else os.path.basename(row['set_to']))
        out.append({'ref': row['ref'], 'status': 'done', 'note': 'ok'})
    if rename:
        page.rename(*rename)
    return out


def driver_of(page, log, skip_first=(), rename=None):
    def driver(messages, info):
        msg = prompt_of(messages)
        log['driver'].append(msg)
        rows = json.loads(msg.splitlines()[-1])
        skip = skip_first if len(log['driver']) == 1 else ()
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'results': set_rows(page, rows, skip, rename if len(log['driver']) == 1 else None)})])
    return driver


def answerer_of(log):
    def answerer(messages, info):
        log['answerer'].append(prompt_of(messages))
        return answer_call(info, ANSWERS, PROBLEMS)
    return answerer


# 1. the whole flow on a page with every kind of question
page = FakePage()
log = {'answerer': [], 'driver': []}
r, report = run(page, answerer_of(log), driver_of(page, log, skip_first=('e2',), rename=('e1', 'e101')))
check('the run finishes', r.ok and r.output.status == 'APPLIED', r)
a = log['answerer'][0] if log['answerer'] else ''
check('the answerer got the listing from the row, the graduation date and the resume path',
      len(log['answerer']) == 1 and 'Country: CANADA' in a and 'Company: Acme' in a and 'Graduation date for this application: May 2028' in a
      and '/pf/resume_may2028.pdf' in a, a[:300])
qs = json.loads(a.split('QUESTIONS (JSON):\n')[1].split('\n')[0]) if a else []
by = {q['ref']: q for q in qs}
check('a group is named g:<first option ref> and its options carry refs', by['g:e10']['options'] == [{'ref': 'e10', 'text': 'Yes'}, {'ref': 'e11', 'text': 'No'}], by.get('g:e10'))
check('a button row with no selected state says so', by['g:e20']['options'][0].get('selected') == 'unknown', by.get('g:e20'))
check('a native select lists its options, without refs', by['e5']['options'] == [{'text': 'Alberta'}, {'text': 'British Columbia'}], by.get('e5'))
check('a dropdown\'s options are listed (texts only), and a long list says how many are shown',
      by['e2']['options'] == [{'text': 'Canada'}, {'text': 'United States'}, {'text': 'Other'}] and 'options_note' not in by['e2']
      and '80 options, first 2 shown' in by['e6']['options_note'], (by.get('e2'), by.get('e6')))
check('a trap field is not given to the answerer', 'robots only' not in a and 'e7' not in by)
lists = [c for c in page.commands if 'dropdown' in c]
check('dropdown options are read by ref as JSON, native selects are not opened',
      [c[c.index('--ref') + 1] for c in lists] == ['e2', 'e6'] and all('--json' in c for c in lists), lists)
escapes = [c for c in page.commands if 'key' in c and 'Escape' in c]
check('Escape is pressed only after the list that was left open', len(escapes) == 1, escapes)
doms = [c for c in page.commands if os.path.basename(c[1]) == 'cdp_dom.py']
check('only the last page read saves a snapshot', all('--no-save' in c for c in doms[:-1]) and '--no-save' not in doms[-1] and '--answers' in doms[-1], doms)
first = json.loads(log['driver'][0].splitlines()[-1])
byd = {x['ref']: x for x in first}
check('the driver got the answers to set (not the skipped one, not the made-up ref)',
      sorted(byd) == sorted(['e1', 'e2', 'e3', 'g:e10', 'e5', 'g:e20']), sorted(byd))
check('a group row carries the refs of the options to pick, a select row the option texts',
      byd['g:e10']['option_refs'] == ['e10'] and byd['g:e10']['options'][0] == {'ref': 'e10', 'text': 'Yes'}
      and byd['e5']['options'] == [{'text': 'Alberta'}, {'text': 'British Columbia'}] and 'option_refs' not in byd['e5']
      and byd['e2']['options'] == [{'text': 'Canada'}, {'text': 'United States'}, {'text': 'Other'}], byd)
second = json.loads(log['driver'][1].splitlines()[-1]) if len(log['driver']) > 1 else []
check('only the field the page did not show goes back, with what the page shows now',
      len(log['driver']) == 2 and [x['ref'] for x in second] == ['e2'] and 'page_shows_now' in second[0], log['driver'][1:])
check('a control drawn again with a new ref is found by its label', 'Phone' not in report.split('problems:')[-1] and ' 0 answers not shown' in report, report)
check('the report counts and numbers the problems', report.startswith('fill_page: set 7, kept 0, skipped 1') and 'NOTE' not in report
      and "1. [missing_fact] 'Hours per week'" in report, report)
check('an answer for a question that is not on the page is the answerer\'s error, not a mismatch',
      "[answerer error] 'Gone'" in report and 'mismatch' not in report, report)
check('buttons that show no selected state are not retried but reported', "cannot verify" in report and "'Open to relocation'" in report, report)
check('the report shows the file slot and the empty required questions',
      "file slot 'Resume': shows resume_may2028.pdf" in report and 'required but still empty' not in report, report)
check('the helpers\' requests count in the applicant\'s usage (2 navigator + 1 answerer + 2 driver)', r.requests == 5, r.requests)
logfile = os.path.join(tmp, 'run_logs', 'agent_logs', r.log)
events = open(logfile + '.jsonl', encoding='utf-8').read() if os.path.exists(logfile + '.jsonl') else ''
check('the run log holds the helpers\' steps tagged', '[answerer]' in events and '[driver]' in events, events[:300])
check('the report stays short', len(report.splitlines()) <= 15, len(report.splitlines()))

# 2. a value that never shows is retried twice more, then reported as a problem with the driver's note
page = FakePage()
log = {'answerer': [], 'driver': []}


def driver_never_sets_country(messages, info):
    log['driver'].append(prompt_of(messages))
    rows = json.loads(prompt_of(messages).splitlines()[-1])
    set_rows(page, [x for x in rows if x['ref'] != 'e2'])
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'results': [
        {'ref': x['ref'], 'status': 'failed' if x['ref'] == 'e2' else 'done', 'note': 'the list closed'} for x in rows]})])


r, report = run(page, answerer_of(log), driver_never_sets_country)
check('the driver runs three times at most (the first try and two more)', len(log['driver']) == 3, len(log['driver']))
check('what is left becomes a numbered problem with the driver\'s note',
      "[mismatch] 'Country' - wanted 'Canada'" in report and 'the list closed' in report and ' 1 answers not shown' in report, report)
check('required questions that stay empty are listed', "required but still empty: 'Country'" in report, report)

# 3. an answer the page already shows is not sent to the driver
page = FakePage()
page.set('e1', '604-555-0100')
page.set('e2', 'Canada')
page.set('e3', 'resume_may2028.pdf')
page.set('e10', 'Yes')
page.set('e5', 'British Columbia')
log = {'answerer': [], 'driver': []}
r, report = run(page, answerer_of(log), driver_never_sets_country)
check('values already shown are not set again; only the field the page cannot show is sent', len(log['driver']) == 1 and [x['ref'] for x in json.loads(log['driver'][0].splitlines()[-1])] == ['g:e20'] and ' 0 answers not shown' in report, (log['driver'], report))

# 4. comparing values
Q = lambda **k: dict(dict(ref='e9', id='e9', label='x', type='text', filled=True, value=''), **k)  # noqa: E731
YN = lambda a, b: [opt('e1', 'Yes', a), opt('e2', 'No', b)]  # noqa: E731
j = fill_page.judge
OK, BAD, UNK = fill_page.OK, fill_page.MISMATCH, fill_page.UNVERIFIED
check('case and spacing are ignored', j('  John  SMITH', Q(value='john smith')) == OK)
check('a shown value may contain the pick as whole words, not as part of another word',
      j('Canada', Q(type='dropdown', value='Canada (CA)')) == OK and j('No', Q(type='dropdown', value='None of the above')) == BAD
      and j('Yes', Q(type='dropdown', value='No')) == BAD)
check('formatting differences of one value are not mismatches', j('604-555-0100', Q(value='(604) 555 0100')) == OK and j('052028', Q(value='05/2028')) == OK)
check('different values do not match', j('Canada', Q(value='United States')) == BAD and j('Canada', Q(value='')) == BAD)
check('every pick of a multi-select must show', j('Ann\nBob', Q(type='combobox', value='Ann, Bob')) == OK and j('Ann\nBob', Q(type='combobox', value='Ann')) == BAD)
check('a choice must show exactly the picked options',
      j('Yes', Q(type='radio', options=YN(True, False))) == OK and j('No', Q(type='radio', options=YN(True, False))) == BAD
      and j('Yes\nNo', Q(type='checkbox', options=YN(True, True))) == OK and j('Yes', Q(type='checkbox', options=YN(True, True))) == BAD)
check('an option label that only contains the pick is not the pick', j('Yes', Q(type='radio', options=[opt('e1', 'Yes, with sponsorship', True)])) == BAD)
check('buttons with no selected state cannot be verified', j('Yes', Q(type='buttons', options=YN(None, None))) == UNK
      and j('Yes', Q(type='buttons', options=YN(True, False))) == OK)
check('a masked value cannot be verified', j('123', Q(value='[not recorded]')) == UNK)
check('a single checkbox is checked or not; unchecked matches a clear or no intent',
      j('yes', Q(type='checkbox')) == OK and j('yes', Q(type='checkbox', filled=False)) == BAD and j('no', Q(type='checkbox', filled=False)) == OK
      and j('', Q(type='checkbox', filled=False)) == OK and j('unchecked', Q(type='checkbox', filled=True)) == BAD)
check('an empty wanted value means the field must be empty', j('', Q(value='', filled=False)) == OK and j('', Q(value='abc')) == BAD)
check('a file slot shows the file name', j('/a/b/resume.pdf', Q(type='file', value='Resume.pdf Remove')) == OK and j('/a/b/resume.pdf', Q(type='file', value='')) == BAD
      and j('/a/b/resume.pdf', Q(type='file', value='old_cv.pdf')) == BAD)
check('option lines of the text form are read, other lines are not',
      fill_page.parse_options('dropdown x\noptions (3): [\'a\']\n  e4 | Canada\n  f2:e5 | Other, please say\n  e4 | Canada\nthe list is left open: pick one')
      == ([{'ref': 'e4', 'text': 'Canada'}, {'ref': 'f2:e5', 'text': 'Other, please say'}], 3, True))
check('the JSON form is read', fill_page.parse_options('x\n{"n": 70, "options": [{"ref": "e1", "text": "A"}], "left_open": false}\n-> u')
      == ([{'ref': 'e1', 'text': 'A'}], 70, False))

# 5. a page that cannot be read, a failing answerer, no time, no requests and a failing driver give a clear result
page = FakePage()
page.errors = 'could not read the page (still loading or crashed)'
r, report = run(page, answerer_of({'answerer': [], 'driver': []}), driver_never_sets_country)
check('the inspector\'s JSON error is reported, not raised', report.startswith('fill_page FAILED before filling') and 'still loading' in report, report)
page = FakePage()


def broken_answerer(messages, info):
    raise RuntimeError('endpoint down')


r, report = run(page, broken_answerer, driver_never_sets_country)
check('a failing answerer is reported to the applicant', report.startswith('fill_page FAILED before filling') and 'endpoint down' in report, report)
page = FakePage()
r, report = run(page, answerer_of({'answerer': [], 'driver': []}), driver_never_sets_country, seconds=100)
check('with too little time left the report says it ran out of time', 'out of time' in report and report.startswith('fill_page FAILED before filling'), report)

page = FakePage()


def broken_driver(messages, info):
    raise RuntimeError('driver endpoint down')


log = {'answerer': [], 'driver': []}
r, report = run(page, answerer_of(log), broken_driver)
check('a failing driver stops the loop but the report is still made, with a note and the page\'s state',
      report.startswith('fill_page: set 7') and 'NOTE: the driver stopped (RuntimeError: driver endpoint down)' in report
      and "[mismatch] 'Phone'" in report and r.ok, report)
old = roles.LIMITS['applicant']
roles.LIMITS['applicant'] = (6, 2700)
page = FakePage()
log = {'answerer': [], 'driver': []}
r, report = run(page, answerer_of(log), driver_of(page, log))
roles.LIMITS['applicant'] = old
check('the helpers never use more requests than the applicant has left', 'the driver stopped (out of model requests' in report and r.ok and r.requests <= 6, (r.requests, report))

print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
