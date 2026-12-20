#!/usr/bin/env python3
"""Self-test for fill_page.py: decide_answers (an answerer decides; the lines the navigator sets) and check_answers (plain
code compares the page with that plan). The page and the answerer are fakes (a fake runner that prints what
cdp_dom.py --json and cdp_act.py dropdown --list --json print, and a FunctionModel): no network, no browser."""
import json
import os
import shlex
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
        self.commands, self.errors, self.url, self.messages, self.captcha = [], None, 'https://x.test/apply', [], []

    def find(self, ref):
        return next(q for q in self.q if q['ref'] == ref or any(o['ref'] == ref for o in q['options']))

    def pick(self, ref, value):  # native select: add one pick (a multi-select keeps the others)
        q = self.find(ref)
        for o in q['options']:
            o['selected'] = o['selected'] and bool(q.get('multiple')) or o['text'] == value
        q['filled'] = True
        q['value'] = ', '.join(o['text'] for o in q['options'] if o['selected'])

    def tick(self, ref, on):  # a checkbox or radio option, or a single checkbox
        q = self.find(ref)
        if q['options']:
            for o in q['options']:
                if o['ref'] == ref:
                    o['selected'] = on
                elif q['type'] == 'radio' and on:
                    o['selected'] = False
            q['filled'] = any(o['selected'] for o in q['options'])
        else:
            q['filled'] = on

    def set(self, ref, value):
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

    def next_step(self):  # the same URL now shows a different step of the form: other questions, new refs
        self.q = [question('e50', 'Why us', 'textarea', required=True), question('e51', 'Visa status', 'select', options=[opt('', 'None')])]

    def dom(self, argv):
        if self.errors:
            return json.dumps({'error': self.errors}), '', 2
        return json.dumps({'url': self.url, 'title': 'Apply', 'questions': self.q, 'actions': [], 'errors': self.messages, 'captcha': self.captcha}), '', 0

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


def do_lines(page, text, skip=()):
    """What a working navigator does with decide_answers' commands: run each one against the page."""
    for line in text.splitlines():
        if not line.startswith('python3 '):
            continue
        argv = shlex.split(line)
        sub, opts, i = argv[2], {}, 3
        while i < len(argv):
            if argv[i] in ('--clear', '--off'):
                opts[argv[i]] = True
                i += 1
            else:
                opts[argv[i]] = argv[i + 1]
                i += 2
        ref = opts['--ref']
        if ref in skip:
            continue
        if sub == 'type':
            page.set(ref, opts['--value'])
        elif sub == 'select':
            page.pick(ref, opts['--value'])
        elif sub == 'dropdown':
            q = page.find(ref)
            page.set(ref, ', '.join(filter(None, [q['value'], opts['--value']])) if q.get('multiple') else opts['--value'])
        elif sub == 'check':
            page.tick(ref, '--off' not in opts)
        elif sub == 'upload':
            page.set(ref, os.path.basename(opts['--file']))


def run(page, answerer, steps, seconds=None):
    """Run the applicant with a navigator that makes the given tool calls in turn. steps: [(hook, tool, args)]; hook(page)
    runs just before the call (it plays the navigator setting fields). Returns (result, the tool returns)."""
    returns = []

    def navigator(messages, info):
        rets = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        returns[:] = [p.content for p in rets]
        if len(rets) < len(steps):
            hook, tool, args = steps[len(rets)]
            if hook:
                hook(page, returns)
            return ModelResponse(parts=[ToolCallPart(tool, args)])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {'status': 'APPLIED', 'reason': 'x'})])
    row = dict(company='Acme', title='Intern', location='Toronto', country='CANADA', url='https://x.test/j/1')
    r = roles.run_role('applicant', roles.listing_task(row, '/tmp/run.jsonl'), model=FunctionModel(navigator), seconds=seconds, row=row,
                       helpers={'answerer': FunctionModel(answerer)}, runner=page.runner)
    return r, returns


DECIDE = ('decide_answers', {'graduation_date': 'May 2028', 'resume_pdf': '/pf/resume_may2028.pdf'})
CHECK = ('check_answers', {})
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


def answerer_of(log, answers=ANSWERS, problems=PROBLEMS):
    def answerer(messages, info):
        log.append(prompt_of(messages))
        return answer_call(info, answers, problems)
    return answerer


def set_all(skip=()):
    return lambda page, returns: do_lines(page, returns[0], skip)


# 1. decide_answers on a page with every kind of question
page = FakePage()
log = []
r, rets = run(page, answerer_of(log), [(None, *DECIDE)])
out = rets[0] if rets else ''
check('the run finishes', r.ok and r.output.status == 'APPLIED', r)
a = log[0] if log else ''
check('the answerer got the listing from the row, the graduation date and the resume path',
      len(log) == 1 and 'Country: CANADA' in a and 'Company: Acme' in a and 'Graduation date for this application: May 2028' in a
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
check('decide_answers reads the page without saving a snapshot', len(doms) == 1 and '--no-save' in doms[0] and '--json' in doms[0] and '--answers' in doms[0], doms)
lines = out.splitlines()
check('the first line counts the fields to set', lines[0] == 'decide_answers: 6 fields to set', lines[:1])
def has(out, label, *cmds):
    """The echo line of a field, then its commands (each ends with the given tail) in order."""
    ls = out.splitlines()
    echo = 'echo ' + shlex.quote(label)
    if echo not in ls:
        return False
    after = ls[ls.index(echo) + 1:][:len(cmds)]
    return len(after) == len(cmds) and all(l.startswith('python3 ') and l.endswith(c) for l, c in zip(after, cmds))


check('a text field, a dropdown and a file get a label line and a ready command with the value shell-quoted',
      has(out, 'Phone', 'cdp_act.py type --ref e1 --value 604-555-0100 --clear') and has(out, 'Country', 'cdp_act.py dropdown --ref e2 --value Canada')
      and has(out, 'Resume', 'cdp_act.py upload --ref e3 --file /pf/resume_may2028.pdf'), out)
check('a group row gives the option ref to check, not the group id', has(out, 'Authorized to work in Canada', 'cdp_act.py check --ref e10') and 'g:e10' not in out, out)
check('a native select gets the exact option text, quoted', has(out, 'Province', "cdp_act.py select --ref e5 --value 'British Columbia'"), out)
check('buttons that show no selected state are listed (they cannot be checked)', has(out, 'Open to relocation', 'cdp_act.py click --ref e20'), out)
check('every command runs cdp_act.py by the path form the prompts use', all(l.startswith('python3 ') and 'cdp_act.py ' in l for l in lines if not l.startswith(('echo ', 'set -e', 'Run this', 'KEEP', 'decide', 'problems', '1.', '2.', '3.')))
      and fill_page.script_arg('cdp_act.py').endswith('cdp_act.py') and (fill_page.script_arg('cdp_act.py').startswith('~/') or os.path.isabs(fill_page.script_arg('cdp_act.py').strip("'"))), lines[:3])
check('a skipped question is not listed', 'Nickname' not in out)
check('KEEP, SKIP and shown counts follow the lines', 'KEEP 0, SKIP 1, already shown 0' in lines, out)
check('the problems are numbered, an answer for a question not on the page is the answerer\'s error',
      "1. [missing_fact] 'Hours per week' - not in profile" in out and "2. [answerer error] 'Gone'" in out, out)
check('the output stays short', len(lines) <= 24, len(lines))
check('the fields come as one block that stops at the first failure, with a timeout of 30 s a command',
      lines[1].startswith('Run this block as printed in one shell call (timeout ') and lines[2] == 'set -e'
      and 'timeout %d)' % (30 * sum(l.startswith('python3 ') for l in lines)) in lines[1], lines[:3])
check('a label with an apostrophe or a # reads back whole from its echo line', shlex.split('echo ' + shlex.quote("Applicant's name # 2")) == ['echo', "Applicant's name # 2"])
check('the answerer\'s request counts in the applicant\'s usage (2 navigator + 1 answerer)', r.requests == 3, r.requests)
check('the answerer is run by run_answerer, with its own minimum time', hasattr(fill_page, 'run_answerer') and fill_page.MIN_ANSWERER_SECONDS == 20 and not hasattr(fill_page, 'run_helper'))
logfile = os.path.join(tmp, 'run_logs', 'agent_logs', r.log)
events = open(logfile + '.jsonl', encoding='utf-8').read() if os.path.exists(logfile + '.jsonl') else ''
check('the run log holds the answerer\'s steps tagged', '[answerer]' in events and '[driver]' not in events, events[:300])

# 2. several picks, and a group none of whose options reads the wanted value
page = FakePage()
page.q = [question('e1', 'Languages', 'select', options=[opt('', 'English'), opt('', 'French'), opt('', 'Urdu')], multiple=True),
          question('', 'Years', 'radio', options=[opt('e10', '1'), opt('e11', '2')]),
          question('', 'Skills', 'checkbox', options=[opt('e20', 'Python'), opt('e21', 'Java'), opt('e22', 'C')]),
          question('e5', 'Why us', 'text')]
essay = 'Line one "quoted".\nLine two.'
r, rets = run(page, answerer_of([], [
    {'ref': 'e1', 'label': 'Languages', 'action': 'set', 'value': 'English\nFrench'},
    {'ref': 'g:e10', 'label': 'Years', 'action': 'set', 'value': '3+'},
    {'ref': 'g:e20', 'label': 'Skills', 'action': 'set', 'value': 'Python\nC'},
    {'ref': 'e5', 'label': 'Why us', 'action': 'set', 'value': essay}], []), [(None, *DECIDE)])
out = rets[0] if rets else ''
check('several picks of a select are one command each', has(out, 'Languages', 'select --ref e1 --value English', 'select --ref e1 --value French'), out)
check('a checkbox group gets one check command per option', has(out, 'Skills', 'check --ref e20', 'check --ref e22'), out)
check('a group with no option of that text is a problem, not a command', '[other] \'Years\' - no option reads "3+"' in out and 'e10' not in out, out)
start = out.index('python3', out.index("echo 'Why us'"))
argv = shlex.split(out[start:out.index(' --clear', start) + len(' --clear')])
check('a long text is shell-quoted so its newlines and quotes survive', argv[3:] == ['--ref', 'e5', '--value', essay, '--clear'], argv)

# 3. answers the page already shows are not listed
page = FakePage()
page.set('e1', '604-555-0100')
page.set('e2', 'Canada')
page.set('e3', 'resume_may2028.pdf')
page.set('e10', 'Yes')
page.set('e5', 'British Columbia')
r, rets = run(page, answerer_of([]), [(None, *DECIDE)])
out = rets[0] if rets else ''
check('values already shown are not listed; only the buttons the page cannot show are', out.splitlines()[:4] == ['decide_answers: 1 fields to set', out.splitlines()[1], 'set -e', "echo 'Open to relocation'"]
      and 'click --ref e20' in out.splitlines()[4] and 'already shown 5' in out, out)

# 4. check_answers after setting every field but one
page = FakePage()
log = []
r, rets = run(page, answerer_of(log), [(None, *DECIDE), (set_all(skip=('e2',)), *CHECK)])
rep = rets[1] if len(rets) > 1 else ''
doms = [c for c in page.commands if os.path.basename(c[1]) == 'cdp_dom.py']
check('check_answers reads the page again and this read saves the snapshot', len(doms) == 2 and '--no-save' not in doms[1] and '--json' in doms[1] and '--answers' in doms[1], doms)
check('check_answers asks the model nothing', len(log) == 1 and r.requests == 4, (len(log), r.requests))
check('a field that does not show its answer is listed with label, ref, wanted and shown',
      '1 answers not shown:' in rep and "1. 'Country' [e2]: wanted \"Canada\", page shows ''" in rep and 'Phone' not in rep.split('required')[0], rep)
check('required questions still empty are listed with their refs', "required but still empty: 'Country' [e2]" in rep, rep)
check('buttons that show no selected state are "cannot verify", not a mismatch', "cannot verify" in rep and "'Open to relocation'" in rep and 'relocation' not in rep.split('cannot verify')[0], rep)
check('the file slot line shows the attached name', "file slot 'Resume': shows resume_may2028.pdf" in rep, rep)

# 5. everything shown; a control drawn again with a new ref; page messages and a CAPTCHA
page = FakePage()
r, rets = run(page, answerer_of([], ANSWERS, []), [(None, *DECIDE), (set_all(), *CHECK),
                                                  (lambda p, _: p.rename('e1', 'e101'), *CHECK)])
check('a clean page says all answers shown (the buttons are only "cannot verify")', rets[1].splitlines()[0] == 'check_answers: all answers shown', rets[1])
check('a control drawn again with a new ref is found by its label', rets[2].splitlines()[0] == 'check_answers: all answers shown', rets[2])
page = FakePage()
page.messages, page.captcha = ['Phone is invalid'], [{'state': 'shown', 'vendor': 'recaptcha'}, {'state': 'hidden', 'vendor': 'hcaptcha'}]
r, rets = run(page, answerer_of([], ANSWERS, []), [(None, *DECIDE), (set_all(), *CHECK)])
check('the page\'s own messages and a CAPTCHA are reported', 'page messages: Phone is invalid' in rets[1] and 'captcha:' in rets[1] and 'recaptcha' in rets[1] and 'hcaptcha' not in rets[1]
      and 'all answers shown' not in rets[1], rets[1])
page = FakePage()
extra = question('e30', 'Hours per week', required=True)
r, rets = run(page, answerer_of([], ANSWERS, []), [(None, *DECIDE), (lambda p, _: (do_lines(p, _[0]), p.q.append(extra)), *CHECK)])
check('a required question that was not decided is listed apart', "required, not decided yet (call decide_answers again): 'Hours per week' [e30]" in rets[1], rets[1])

# 6. no plan: check_answers first, and a plan kept for another URL
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *CHECK)])
check('with no plan for the page it says so and names decide_answers', 'no answers were decided for this page' in rets[0] and 'decide_answers' in rets[0], rets)
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *DECIDE), (lambda p, _: setattr(p, 'url', 'https://x.test/apply/2'), *CHECK)])
check('a plan belongs to the page it was made for: another URL is a changed page', 'the page changed since decide_answers' in rets[1] and 'apply/2' in rets[1], rets)
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *DECIDE), (lambda p, _: p.next_step(), *CHECK)])
check('the same URL showing another step (the decided fields gone) is a changed page, not a list of mismatches',
      rets[1].startswith('check_answers: the page changed since decide_answers (7 of 7 decided fields are gone, url https://x.test/apply)')
      and 'call decide_answers for this page' in rets[1] and 'answers not shown' not in rets[1], rets[1])
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *DECIDE), (lambda p, _: (do_lines(p, _[0]), p.rename('e1', 'e101'), p.rename('e4', 'e104')), *CHECK)])
check('a few controls drawn again are found by label and type; the plan is not stale', 'changed since' not in rets[1] and 'all answers shown' in rets[1], rets[1])
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *DECIDE), (lambda p, _: (p.rename('e1', 'e101'), p.find('e101').update(type='textarea')), *CHECK)])
check('a label match of another type is not the same question', 'wanted "604-555-0100"' in rets[1] and '[e1]' in rets[1], rets[1])


# 4. comparing values
Q = lambda **k: dict(dict(ref='e9', id='e9', label='x', type='text', filled=True, value=''), **k)  # noqa: E731
YN = lambda a, b: [opt('e1', 'Yes', a), opt('e2', 'No', b)]  # noqa: E731
j = fill_page.judge
OK, BAD, UNK = fill_page.OK, fill_page.MISMATCH, fill_page.UNVERIFIED
check('case and spacing are ignored', j('  John  SMITH', Q(value='john smith')) == OK)
check('a shown value may contain the pick as whole words, not as part of another word',
      j('Canada', Q(type='dropdown', value='Canada (CA)')) == OK and j('No', Q(type='dropdown', value='None of the above')) == BAD
      and j('Yes', Q(type='dropdown', value='No')) == BAD)
check('a text field is equal or the same date, never a containment', j('Canada', Q(value='Canada Goose')) == BAD and j('Canada', Q(value='Canada')) == OK
      and j('No', Q(type='textarea', value='Not sure')) == BAD)
check('a long text the inspector cut at 300 characters is the start of the wanted text',
      j('word ' * 80, Q(type='textarea', value=('word ' * 80)[:300].strip())) == OK and j('word ' * 80, Q(type='textarea', value='word word')) == BAD)
check('the same date in other formats matches; another date does not',
      j('2028-05-01', Q(type='date', value='05/01/2028')) == OK and j('2028-05-01', Q(value='05012028')) == OK and j('05012028', Q(value='05/01/2028')) == OK
      and j('05012028', Q(type='date', value='2028-05-01')) == OK and j('2028-05-01', Q(type='date', value='05/02/2028')) == BAD and j('052028', Q(value='05/2028')) == OK)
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


# 6b. checkbox groups, lists with chips, dates, a value that is searched for
page = FakePage()
page.q = [question('', 'Skills', 'checkbox', required=True, options=[opt('e20', 'Python', True), opt('e21', 'Java', True), opt('e22', 'C')]),
          question('', 'Notify', 'checkbox', options=[opt('e30', 'Email', True), opt('e31', 'SMS')]),
          question('e40', 'Interests', 'combobox', filled=True, value='Zed'),
          question('e41', 'Newsletter', 'checkbox', filled=True),
          question('e42', 'Start date', 'date'),
          question('e43', 'City', 'combobox')]
page.listing = {'e40': {'n': 2, 'options': ['Ann', 'Bob'], 'left_open': False}, 'e43': {'n': 2, 'options': ['Toronto', 'Vancouver'], 'left_open': False}}
log = []
r, rets = run(page, answerer_of(log, [
    {'ref': 'g:e20', 'label': 'Skills', 'action': 'set', 'value': 'Python\nC'},
    {'ref': 'g:e30', 'label': 'Notify', 'action': 'set', 'value': ''},
    {'ref': 'e40', 'label': 'Interests', 'action': 'set', 'value': 'Ann\nBob'},
    {'ref': 'e41', 'label': 'Newsletter', 'action': 'set', 'value': 'no'},
    {'ref': 'e42', 'label': 'Start date', 'action': 'set', 'value': '2028-05-01'},
    {'ref': 'e43', 'label': 'City', 'action': 'set', 'value': 'Montreal'}], []), [(None, *DECIDE)])
out = rets[0] if rets else ''
check('a checkbox group ticks the wanted options and unticks the selected ones that are not wanted',
      has(out, 'Skills', 'check --ref e22', 'check --ref e21 --off'), out)
check('an empty wanted value for a checkbox group unticks what is selected, instead of "no option reads"',
      has(out, 'Notify', 'check --ref e30 --off') and 'no option reads' not in out, out)
check('a multi-pick list that shows a pick that is not wanted is a problem to fix by hand, with no commands',
      "[other] 'Interests' - remove Zed first" in out and '--ref e40' not in out, out)
check('a single checkbox is unticked with --off', has(out, 'Newsletter', 'check --ref e41 --off'), out)
check('a date input is told its format and typed as given', has(out, 'Start date', 'type --ref e42 --value 2028-05-01 --clear')
      and '"format": "YYYY-MM-DD"' in (log[0] if log else ''), out)
check('a value not among the listed options is marked (search); a listed one is not', has(out, 'City (search)', 'dropdown --ref e43 --value Montreal'), out)
do_lines(page, out)
check('a checkbox group answered with an unticked option then reads as shown', page.find('e21')['options'][1]['selected'] is False and page.find('e20')['options'][0]['selected'] is True)

# 6c. a required question the answerer gave no entry for; a popup's list is closed by its trigger; a long native select
page = FakePage()
page.q = [question('e1', 'Phone', required=True), question('e30', 'Hours per week', required=True), question('e2', 'Country', 'dropdown', popup=True)]
page.listing = {'e2': {'n': 3, 'options': ['Canada', 'United States', 'Other'], 'left_open': True}}
r, rets = run(page, answerer_of([], [{'ref': 'e1', 'label': 'Phone', 'action': 'set', 'value': '1'}], []), [(None, *DECIDE)])
out = rets[0] if rets else ''
check('a required question with no answer entry is an answerer error with its ref', "[answerer error] 'Hours per week' - no answer given (ref e30)" in out, out)
click = [c for c in page.commands if os.path.basename(c[1]) == 'cdp_act.py' and 'click' in c]
check('a list opened inside a popup is closed by clicking its trigger, not by Escape',
      len(click) == 1 and click[0][click[0].index('--ref') + 1] == 'e2' and not [c for c in page.commands if 'Escape' in c], page.commands)
many = fill_page.prepare({'questions': [question('e1', 'Country', 'select', options=[opt('', 'C%d' % i, i == 70) for i in range(80)])]})['questions'][0]
check('a native select with many options keeps the first MAX_OPTIONS and the chosen one, and says so',
      len(many['options']) == fill_page.MAX_OPTIONS + 1 and many['options'][-1]['text'] == 'C70' and '80 options, first 60 shown' in many['options_note'], many.get('options_note'))
check('a short select is left whole', 'options_note' not in fill_page.prepare({'questions': [question('e1', 'P', 'select', options=[opt('', 'A')])]})['questions'][0])

# 6d. a page that breaks the tools (an option with no text that is chosen)
page = FakePage()
page.q = [question('e5', 'Province', 'select', options=[{'ref': '', 'selected': True}])]
r, rets = run(page, answerer_of([], [{'ref': 'e5', 'label': 'Province', 'action': 'set', 'value': 'Alberta'}], []), [(None, *DECIDE), (None, *CHECK)])
check('an exception inside either tool is returned as FAILED text, not raised', r.ok and rets[0].startswith('decide_answers FAILED: KeyError') and rets[1].startswith('check_answers FAILED: KeyError'), (r.error, rets))

# 7. a page that cannot be read, a failing answerer, no time and no requests give a clear result
page = FakePage()
page.errors = 'could not read the page (still loading or crashed)'
r, rets = run(page, answerer_of([]), [(None, *DECIDE), (None, *CHECK)])
check('the inspector\'s JSON error is reported, not raised', rets[0].startswith('decide_answers FAILED') and 'still loading' in rets[0]
      and rets[1].startswith('check_answers FAILED') and r.ok, rets)


def broken_answerer(messages, info):
    raise RuntimeError('endpoint down')


page = FakePage()
r, rets = run(page, broken_answerer, [(None, *DECIDE)])
check('a failing answerer is reported to the applicant', rets[0].startswith('decide_answers FAILED') and 'endpoint down' in rets[0] and r.ok, rets)
page = FakePage()
r, rets = run(page, answerer_of([]), [(None, *DECIDE)], seconds=100)
check('with too little time left the answerer is not run', rets[0].startswith('decide_answers FAILED') and 'out of time' in rets[0], rets)
old = roles.LIMITS['applicant']
roles.LIMITS['applicant'] = (4, 2700)
page = FakePage()
log = []
r, rets = run(page, answerer_of(log), [(None, *DECIDE)])
roles.LIMITS['applicant'] = old
check('the answerer never uses more requests than the applicant has left', 'out of model requests' in rets[0] and not log and r.ok, (r.requests, rets))
check('the answerer\'s time cap is its own limit', roles.LIMITS['answerer'][1] == 150 and fill_page.RESERVE_SECONDS == 90)

# 8. a required transcript slot: the transcript path is on hand, a wrong file there is replaced, and a skip is overridden
import portfolio  # noqa: E402
tdir = tempfile.mkdtemp(prefix='fill_page_docs_')
portfolio.DOCUMENTS['transcript'] = (os.path.join(tdir, 'transcript_x.pdf'), portfolio.DOCUMENTS['transcript'][1])
open(portfolio.DOCUMENTS['transcript'][0], 'w').write('SECRET-TRANSCRIPT-CONTENT')
tpath = portfolio.DOCUMENTS['transcript'][0]
page = FakePage()
page.q = [question('e3', 'Resume', 'file', required=True, filled=True, value='resume_may2028.pdf'),
          question('e8', 'Please upload your college/university transcript', 'file', required=True, filled=True, value='stray.pdf'),
          question('e9', 'Cover letter', 'file', required=True)]
log = []
r, rets = run(page, answerer_of(log, [
    {'ref': 'e3', 'label': 'Resume', 'action': 'keep', 'why': 'file shown'},
    {'ref': 'e8', 'label': 'Please upload your college/university transcript', 'action': 'skip', 'why': 'navigator note'}],
    [{'label': 'Please upload your college/university transcript', 'kind': 'missing_fact', 'detail': 'no transcript'},
     {'label': 'Cover letter', 'kind': 'missing_fact', 'detail': 'needs a cover letter file'}]),
    [(None, *DECIDE), (set_all(), *CHECK)])
a = log[0] if log else ''
out = rets[0] if rets else ''
check('FILES ON HAND lists the resume and the transcript paths, never contents',
      'FILES ON HAND' in a and '- resume: /pf/resume_may2028.pdf' in a and '- transcript: ' + tpath in a and 'SECRET-TRANSCRIPT-CONTENT' not in a, a[:400])
check('a skipped required transcript slot becomes a SET of the transcript path',
      has(out, 'Please upload your college/university transcript', 'cdp_act.py upload --ref e8 --file ' + shlex.quote(tpath)), out)
check('the overridden problem is dropped, the one for a file not on hand stays',
      'no transcript' not in out and "[missing_fact] 'Cover letter'" in out, out)
check('check_answers then sees the transcript file on the page', 'file slot \'Please upload your college/university transcript\': shows transcript_x.pdf' in rets[1]
      and 'not shown' not in rets[1], rets[1])
os.remove(tpath)
check('with no transcript file on hand, nothing is listed or forced', portfolio.documents() == {} and portfolio.document_for('Official Transcript') == 'transcript')

print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
