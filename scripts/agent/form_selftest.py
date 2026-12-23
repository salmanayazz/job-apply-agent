#!/usr/bin/env python3
"""Self-test for form.py: reading a page, the questions as agents get them, the commands that set answers, applying them, and
comparing what the page shows. The page is a fake (selftest_page.FakePage): no browser, no model."""
import json
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='form_test_')
os.environ['JOB_APPS_RUN_LOGS'] = tmp + '/run_logs'
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import tools  # noqa: E402
import form  # noqa: E402
from selftest_page import FakePage, question, opt  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def listing(page):
    return tools.Listing(row=dict(company='Acme', title='Intern', country='CANADA', url='https://x.test/j/1'), browser=page.browser,
                         graduation='May 2028', resume_pdf='/pf/resume_may2028.pdf', pages=1)


# 1. reading the page
page = FakePage()
L = listing(page)
p = form.read_page(L)
by = {q['id']: q for q in p['questions']}
check('reading does not save a snapshot unless asked', page.commands[-1] == ['cdp_dom', '--json', '--answers', '--no-save'])
form.read_page(L, True)
check('the saved reading drops --no-save', page.commands[-1] == ['cdp_dom', '--json', '--answers'])
check('a group is named g:<first option ref>, a trap field is dropped', 'g:e10' in by and 'g:e20' in by and 'e7' not in by, list(by))
form.add_dropdown_options(p, L)
check('dropdown options are read by ref as JSON (texts only), a native select is not opened',
      by['e2']['options'] == [{'text': 'Canada'}, {'text': 'United States'}, {'text': 'Other'}] and '80 options, first 2 shown' in by['e6']['options_note']
      and not any('e5' in c for c in page.acts('dropdown')), by['e6'])
check('Escape is pressed only after a list left open', page.acts('key') == [['key', 'Escape']], page.acts('key'))
page.errors = 'still loading'
try:
    form.read_page(L)
    check('a page that cannot be read raises', False)
except RuntimeError as e:
    check('a page that cannot be read raises with the reason', 'still loading' in str(e), e)
page.errors = None
popup = FakePage([question('e2', 'Country', 'dropdown', popup=True)])
form.add_dropdown_options(form.read_page(listing(popup)), listing(popup))
check('a list opened inside a popup is closed by clicking its trigger, not by Escape',
      popup.acts('click') == [['click', '--ref', 'e2']] and not popup.acts('key'), popup.commands)
many = form.prepare({'questions': [question('e1', 'Country', 'select', options=[opt('', 'C%d' % i, i == 70) for i in range(80)])]})['questions'][0]
check('a long native select keeps the first MAX_OPTIONS and the chosen one, and says so',
      len(many['options']) == form.MAX_OPTIONS + 1 and many['options'][-1]['text'] == 'C70' and '80 options, first 60 shown' in many['options_note'])

# 2. the questions as the agents get them
import portfolio  # noqa: E402
cq = form.compact_question(by['g:e20'])
check('a button row with no selected state says so; options of a group carry refs', cq['options'][0] == {'ref': 'e20', 'text': 'Yes', 'selected': 'unknown'}, cq)
check('a date input is told its format', form.compact_question(question('e9', 'Start', 'date', id='e9'))['format'] == 'YYYY-MM-DD')
cq2 = form.compact_question(dict(by['g:e20'], seen='Yes'), refs=False)
check('without refs the options are texts only; a value the scout saw is kept', cq2['options'][0] == {'text': 'Yes', 'selected': 'unknown'}
      and cq2['seen'] == 'Yes', cq2)

# 3. comparing values
Q = lambda **k: dict(dict(ref='e9', id='e9', label='x', type='text', filled=True, value=''), **k)  # noqa: E731
YN = lambda a, b: [opt('e1', 'Yes', a), opt('e2', 'No', b)]  # noqa: E731
j = form.judge
OK, BAD, UNK = form.OK, form.MISMATCH, form.UNVERIFIED
check('case and spacing are ignored', j('  John  SMITH', Q(value='john smith')) == OK)
check('a list shows the pick as whole words, not as part of another word',
      j('Canada', Q(type='dropdown', value='Canada (CA)')) == OK and j('No', Q(type='dropdown', value='None of the above')) == BAD)
check('a text field is equal or the same date, never a containment', j('Canada', Q(value='Canada Goose')) == BAD and j('No', Q(type='textarea', value='Not sure')) == BAD)
check('a long text cut at 300 characters is the start of the wanted text', j('word ' * 80, Q(type='textarea', value=('word ' * 80)[:300].strip())) == OK)
check('the same date in other formats matches; another date does not',
      j('2028-05-01', Q(type='date', value='05/01/2028')) == OK and j('05012028', Q(value='05/01/2028')) == OK
      and j('2028-05-01', Q(type='date', value='05/02/2028')) == BAD and j('052028', Q(value='05/2028')) == OK)
check('formatting differences are not mismatches', j('604-555-0100', Q(value='(604) 555 0100')) == OK)
check('every pick of a multi-select must show', j('Ann\nBob', Q(type='combobox', value='Ann, Bob')) == OK and j('Ann\nBob', Q(type='combobox', value='Ann')) == BAD)
check('a choice shows exactly the picked options', j('Yes', Q(type='radio', options=YN(True, False))) == OK and j('Yes', Q(type='checkbox', options=YN(True, True))) == BAD
      and j('Yes', Q(type='radio', options=[opt('e1', 'Yes, with sponsorship', True)])) == BAD)
check('buttons with no selected state and masked values cannot be verified', j('Yes', Q(type='buttons', options=YN(None, None))) == UNK and j('1', Q(value='[not recorded]')) == UNK)
check('a single checkbox is checked or not', j('yes', Q(type='checkbox')) == OK and j('no', Q(type='checkbox', filled=False)) == OK and j('unchecked', Q(type='checkbox')) == BAD)
check('an empty wanted value means empty; a file slot shows the file name', j('', Q(value='abc')) == BAD
      and j('/a/b/resume.pdf', Q(type='file', value='Resume.pdf Remove')) == OK and j('/a/b/resume.pdf', Q(type='file', value='old.pdf')) == BAD)
check('both forms of a dropdown listing are read',
      form.parse_options("x\noptions (3): ['a']\n  e4 | Canada\n  f2:e5 | Other\n  e4 | Canada\nthe list is left open") == ([{'ref': 'e4', 'text': 'Canada'}, {'ref': 'f2:e5', 'text': 'Other'}], 3, True)
      and form.parse_options('x\n{"n": 70, "options": [{"ref": "e1", "text": "A"}], "left_open": false}\n-> u') == ([{'ref': 'e1', 'text': 'A'}], 70, False))

# 4. the commands (argv lists, no shell)
C = form.commands
check('a text box is typed and cleared first, the value as one argument', C(Q(), 'line 1\n"quoted" it\'s')[0] == [['type', '--ref', 'e9', '--value', 'line 1\n"quoted" it\'s', '--clear']])
check('a group acts on the wanted option\'s ref', C(by['g:e10'], 'Yes')[0] == [['check', '--ref', 'e10']] and C(by['g:e20'], 'No')[0] == [['click', '--ref', 'e21']])
check('a group with no option of that text is a problem, not a command', C(by['g:e10'], 'Maybe')[1].startswith('no option reads "Maybe"'))
grp = question('', 'Skills', 'checkbox', options=[opt('e20', 'Python', True), opt('e21', 'Java', True), opt('e22', 'C')], id='g:e20')
check('a checkbox group ticks the wanted options and unticks the others', C(grp, 'Python\nC')[0] == [['check', '--ref', 'e22'], ['check', '--ref', 'e21', '--off']])
check('a native select takes one command per pick', C(question('e5', 'L', 'select', options=[opt('', 'A'), opt('', 'B')], id='e5'), 'A\nB')[0]
      == [['select', '--ref', 'e5', '--value', 'A'], ['select', '--ref', 'e5', '--value', 'B']])
check('a multi-pick list showing an unwanted pick is a problem to fix by hand', C(question('e40', 'I', 'combobox', value='Zed', multiple=True, id='e40'), 'Ann\nBob')[1] == 'remove Zed first')
cmds, prob, searched = C(question('e43', 'City', 'combobox', options=[{'text': 'Toronto'}], id='e43'), 'Montreal')
check('a value not among the listed options is searched for', cmds == [['dropdown', '--ref', 'e43', '--value', 'Montreal']] and searched)
check('a file is uploaded; a single checkbox is unticked with --off', C(Q(type='file'), '/a/r.pdf')[0] == [['upload', '--ref', 'e9', '--file', '/a/r.pdf']]
      and C(Q(type='checkbox'), 'no')[0] == [['check', '--ref', 'e9', '--off']])

# 5. applying and checking
page = FakePage()
L = listing(page)
p = form.read_page(L)
P = form.Planned
items = [P('e1', 'Phone', 'text', 'set', '604-555-0100'), P('e2', 'Country', 'dropdown', 'set', 'Canada'), P('e3', 'Resume', 'file', 'set', '/pf/resume_may2028.pdf'),
         P('g:e10', 'Authorized to work in Canada', 'radio', 'set', 'Yes'), P('e5', 'Province', 'select', 'set', 'British Columbia'),
         P('e4', 'Nickname', 'text', 'skip'), P('v1', 'Star rating', 'visual: stars', 'set', '4')]
page.broken.add('e5')
done = form.apply(L, items, p)
check('apply runs the commands of every answer the page does not show, field by field', set(done) == {'e1', 'e2', 'e3', 'g:e10', 'e5'}
      and page.find('e1')['value'] == '604-555-0100' and page.find('e10')['options'][0]['selected'] is True, done)
check('a question only the screenshot shows is left to the filler', 'v1' not in done)
state = form.PageState(1, page.url, 'k', p['questions'], {i.id: i for i in items})
rep = form.check_report(state, form.read_page(L))
check('the check lists the answer the page does not show', [x[0].id for x in rep['mismatch']] == ['e5'] and rep['mismatch'][0][1] == '', rep['mismatch'])
check('the screenshot-only question is unverified, the files are listed', [x.id for x in rep['unverified']] == ['v1'] and rep['files'] == [('Resume', 'resume_may2028.pdf')], rep)
done2 = form.apply(L, items, form.read_page(L))
check('a second apply only retries what is still wrong', set(done2) == {'e5'}, done2)
page.next_step()
check('the same URL showing another step is a changed page', form.check_report(state, form.read_page(L))['gone'])
pg2 = FakePage()
p2 = form.read_page(listing(pg2))
qs2 = [dict(q, required=True) if q['id'] == 'e6' else q for q in p2['questions']]  # the scout says City is required
r2 = form.check_report(form.PageState(1, pg2.url, 'k', qs2), p2)
check('the check counts a question the scout marked required', 'e6' in [q['id'] for q in r2['undecided']]
      and 'e4' not in [q['id'] for q in r2['undecided']], [q['id'] for q in r2['undecided']])
r3 = form.check_report(form.PageState(1, pg2.url, 'k', qs2, {'e2': P('e2', 'Country', 'dropdown', 'skip')}), p2)
check('a required question answered skip is still empty', 'e2' in [q['id'] for q in r3['empty']] and 'e2' not in [q['id'] for q in r3['undecided']], r3['empty'])
check('an ID-shaped value is refused before any command', form.apply_one(L, question('e9', 'x', id='e9'), '123-45-6789')[0].startswith('refused'))

# 6. a required document slot
tdir = tempfile.mkdtemp(prefix='form_docs_')
portfolio.DOCUMENTS['transcript'] = (os.path.join(tdir, 'transcript_x.pdf'), portfolio.DOCUMENTS['transcript'][1])
open(portfolio.DOCUMENTS['transcript'][0], 'w').write('SECRET-TRANSCRIPT-CONTENT')
pg = {'questions': [question('e8', 'Please upload your college/university transcript', 'file', required=True, value='stray.pdf', id='e8'),
                    question('e9', 'Cover letter', 'file', required=True, id='e9')]}
its = {'e8': P('e8', 'Please upload your college/university transcript', 'file', 'skip')}
changed = form.force_documents(its, pg['questions'])
check('a skipped required transcript slot is set to the transcript path; a document not on hand is left alone',
      its['e8'].action == 'set' and its['e8'].value == portfolio.DOCUMENTS['transcript'][0] and 'e9' not in its and changed == [pg['questions'][0]['label']], (its, changed))
os.remove(portfolio.DOCUMENTS['transcript'][0])

b = form.BriefItem('e2', 'Country', 'dropdown', 'United States')
check('a brief allows its value, a pick, or the start of one (search typing), nothing else',
      b.allows('United States') and b.allows('unit') and not b.allows('Canada') and not b.allows('u') and not b.allows(''))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
