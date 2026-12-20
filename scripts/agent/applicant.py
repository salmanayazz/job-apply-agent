#!/usr/bin/env python3
"""The applicant's tools. The applicant never touches the page: each tool runs helpers and checks their work in code.

  navigate(goal)          the navigator works toward a goal (one conversation per listing, continued each call)
  read_posting()          the employer posting the navigator saved
  choose_resume(...)      the graduation date for the posting's limits, the tailor (first try only), the resume PDF;
                          starts the 15 minute clock
  fill_page(notes)        one form page: Simplify (once per page), scout, decider, code sets the sure answers, the filler
                          sets what code could not, code checks the page; returns what is unsure, wrong or missing
  rule(rulings)           the applicant's rulings on unsure answers and problems, applied the same way
  ask(session, message)   continue a helper's conversation (a follow-up question or instruction)
  look()                  a screenshot of the page
  submit()                checks the page in code, writes the PENDING record, then the navigator presses Submit

Most pages need one fill_page and, when it reports unsure answers, one rule.
"""
import asyncio
import json
import os
import re
import sys
from typing import Literal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import tools  # noqa: E402
import form  # noqa: E402
import browser_tools  # noqa: E402
from tools import listing_of, trim, clock_line  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from pydantic_ai import BinaryContent, RunContext  # noqa: E402

MAX_NAVIGATE = 30        # navigator calls per listing
MAX_FILLERS = 3          # filler runs per form page
STOP_KINDS = ('missing_fact', 'must_not_guess')


class Ruling(BaseModel):
    question: str = Field(description='the question id from the report (for a problem without an id: its label)')
    action: Literal['accept', 'set', 'skip'] = Field(description='accept: use the proposed value; set: use value; skip: leave it')
    value: str = ''


def _agents():
    import agents
    return agents


async def _helper(L, role, message, session='', brief=None):
    return await _agents().run_helper(L, role, message, session, brief)


def _fail(name, e):
    return '%s FAILED: %s' % (name, _agents().describe(e))


# ---- navigator ------------------------------------------------------------------------------------------------------------

def navigator_brief(L):
    r = L.row
    return ('Listing: %s - %s (%s, %s)\nListing URL: %s\nSource: %s' % (
        r.get('company', ''), r.get('title', ''), r.get('location', ''), r.get('country', ''), r.get('url', ''), r.get('source', '')))


async def navigate(ctx: RunContext[tools.Run], goal: str) -> str:
    """Have the navigator work toward a goal in the browser and report where it ended. The navigator keeps its
    conversation for the whole listing, so a goal can build on the last one. Typical goals: open the listing, save the
    employer's posting and reach the apply page; sign in (or create the account) and reach the first form page; press
    Next; say what the page shows. It never answers form questions and cannot press Submit (see submit)."""
    L = listing_of(ctx)
    if L.counts['navigate'] >= MAX_NAVIGATE:
        return 'refused: the navigator ran %d times for this listing' % MAX_NAVIGATE
    L.counts['navigate'] += 1
    first = 'navigator' not in L.sessions
    msg = ((navigator_brief(L) + '\n\n') if first else '') + 'GOAL: %s\n%s' % (goal, clock_line(L))
    try:
        o = await _helper(L, 'navigator', msg, 'navigator')
    except Exception as e:
        return _fail('navigate', e)
    return '%s\n%s' % (json.dumps(o.model_dump(), ensure_ascii=False), clock_line(L))


def read_posting(ctx: RunContext[tools.Run]) -> str:
    """The employer's job posting the navigator saved for this application (or, before that, what the listing URL shows)."""
    text = form.posting_text(listing_of(ctx))
    return form.data_block('JOB POSTING', text) if text else 'no posting saved yet: have the navigator save it'


# ---- resume -----------------------------------------------------------------------------------------------------------

def _line(text, key):
    m = re.search(r'^%s:\s*(.+)$' % key, text, re.M)
    return m.group(1).strip() if m else ''


async def choose_resume(ctx: RunContext[tools.Run], on_or_after: str = '', on_or_before: str = '') -> str:
    """Choose the graduation date for this posting and the resume to upload. on_or_after / on_or_before: the posting's
    graduation limits as "Mon YYYY" (leave empty when it sets none). Picks the date in the owner's range closest to the
    default that meets them, has the tailor fit the resume to the posting (first try only), and names the PDF to upload,
    which shows that date. NONE means no date fits: the listing is INELIGIBLE. Starts the 15 minute clock."""
    L = listing_of(ctx)
    args = ['pick'] + (['--on-or-after', on_or_after] if on_or_after else []) + (['--on-or-before', on_or_before] if on_or_before else [])
    code, text = tools.script(L, 'resume_variant.py', *args, timeout=180)
    date = _line(text, 'DATE').replace(' (the default)', '')
    if not date:
        return trim(text.strip(), 1500) + '\n(no graduation date fits: the listing is INELIGIBLE; quote the posting)' if 'NONE' in text else 'choose_resume FAILED: ' + trim(text, 800)
    lines = ['graduation date: %s' % date]
    if not L.tailor:
        if L.variant == 'retry':
            L.tailor = 'skipped on the second try (the first try\'s copy is used if it passed)'
        else:
            L.tailor = await tailor(L)
    lines.append('tailor: %s' % L.tailor)
    uk = L.row.get('uk') or L.row.get('url', '')
    code, pdf = tools.script(L, 'resume_tailor.py', 'pdf', uk, date, timeout=240)
    pdf = pdf.strip().splitlines()[-1] if pdf.strip() else ''
    if code == 0 and pdf.endswith('.pdf'):
        lines.append('resume: the tailored copy (%s)' % os.path.basename(pdf))
    else:
        pdf = _line(text, 'PDF')
        if not pdf or pdf.startswith('NONE'):
            return 'choose_resume FAILED: the resume copy for %s is not built (%s); record FAILED "resume copy for %s not built"' % (date, pdf, date)
        lines.append('resume: the plain resume for that date (%s)' % os.path.basename(pdf))
    L.graduation, L.resume_pdf = date, pdf
    tools.start_clock(L)
    lines.append(clock_line(L))
    return '\n'.join(lines)


async def tailor(L):
    """Run the tailor; a short summary of what it did. A failure never stops the listing (the plain resume is used)."""
    msg = '\n\n'.join([navigator_brief(L), 'RESUME (plain text):\n' + (form.resume_text() or '(missing)'),
                       form.data_block('JOB POSTING', form.posting_text(L, 20000) or '(not saved: tailor from the title)')])
    try:
        o = await _helper(L, 'tailor', msg, 'tailor')
    except Exception as e:
        return 'failed (%s); the plain resume is used' % _agents().describe(e)
    return '%s, %s%s' % (o.result, o.validation[:80], ('; ' + o.why[:120]) if o.why else '')


# ---- form pages -------------------------------------------------------------------------------------------------------

def page_key(page):
    """Which form page this is: its URL and its first questions (a form can show several steps at one URL)."""
    return form.url_key(page.get('url')) + '|' + '|'.join(sorted(q.get('label', '')[:40] for q in page['questions'][:4]))


def scout_message(L, page):
    qs = [form.compact_question(q) for q in page['questions']]
    return '\n'.join(['Form page %d: %s (%s)' % (L.pages, page.get('title', ''), page.get('url', '')),
                      'QUESTIONS FOUND IN THE PAGE CODE (required as the code reads it):',
                      form.data_block('QUESTIONS', json.dumps(qs, ensure_ascii=False)),
                      form.data_block('PAGE MESSAGES', ' | '.join(map(str, page.get('errors') or [])) or '(none)'),
                      'CAPTCHA frames: %s' % (json.dumps(page.get('captcha') or [], ensure_ascii=False) or 'none'),
                      'The screenshot of the visible part is attached (id %s).' % ('s%d' % len(L.shots))])


async def run_scout(L, page):
    """(the scout's view of the page, note): required changes, values only the screenshot shows, questions the code
    missed. Its first message carries a screenshot, registered as the newest shot so it can click_at on it."""
    shot = await asyncio.to_thread(browser_tools.take_shot, L)
    msg = scout_message(L, page)
    content = list(getattr(shot, 'content', None) or [])
    try:
        return await _helper(L, 'scout', [msg] + content if content else msg, 'scout-%d' % L.pages), ''
    except Exception as e:
        return None, _fail('scout', e) + ' (going on with the questions the code found)'


def merge_scout(page, scout):
    """The questions with the scout's required states, seen values and new questions (ids v1, v2, ...)."""
    qs = [dict(q) for q in page['questions']]
    if scout is None:
        return qs
    by_id = {q['id']: q for q in qs}
    for r in scout.required:
        if r.id in by_id:
            by_id[r.id]['required'] = r.required != 'no'
            by_id[r.id]['required_by'] = 'screenshot'
    for s in scout.seen:
        if s.id in by_id:
            by_id[s.id]['seen'] = s.value
    for i, n in enumerate(scout.new_questions, 1):
        qs.append({'id': 'v%d' % i, 'label': n.label, 'type': 'visual: ' + n.kind, 'where': n.where,
                   'required': n.required != 'no', 'options': [{'text': o} for o in n.options]})
    return qs


def plan_from(questions, out):
    """(items, problems) from the decider's output, keeping only answers to questions on the list."""
    by_id = {q['id']: q for q in questions}
    items, problems = {}, []
    for a in out.answers:
        q = by_id.get(a.id)
        if q is None:
            problems.append(['decider error', a.label or a.id, 'answered a question that is not on the page (%s)' % a.id])
            continue
        items[a.id] = form.Planned(a.id, a.label or q.get('label', ''), q.get('type', ''), a.action, a.value, a.why, a.sure)
    for p in out.problems:
        problems.append([p.kind, p.label, p.detail])
    named = {norm_label(p[1]) for p in problems}
    for q in questions:
        if q.get('required') and q['id'] not in items and norm_label(q.get('label')) not in named:
            problems.append(['decider error', q.get('label', ''), 'no answer given (%s)' % q['id']])
    return items, problems


def norm_label(s):
    return ' '.join(str(s or '').lower().split())


def apply_rulings(L, state):
    """The applicant's rulings win over any later decision for the same question (by label, on any page)."""
    for p in state.items.values():
        r = L.rulings.get(norm_label(p.label))
        if r:
            p.action, p.sure = r[0], True
            if r[1] is not None:
                p.value, p.why = r[1], 'ruled by the applicant'
    ruled = {k for k in L.rulings}
    state.problems = [x for x in state.problems if norm_label(x[1]) not in ruled]


def ruling_lines(L):
    return ['%r: %s' % (k, 'leave empty' if a == 'skip' else json.dumps(v, ensure_ascii=False) if v is not None else 'use the proposed answer')
            for k, (a, v) in L.rulings.items()]


def filler_message(L, state, todo):
    lines = ['Form page %d (%s). Set these answers; nothing else. Each line: id | label | type | value | what is wrong.' % (state.n, state.url)]
    for p, why in todo:
        lines.append('%s | %s | %s | %s | %s' % (p.id, p.label, p.type, json.dumps(p.value, ensure_ascii=False), why))
    return '\n'.join(lines)


async def fill(L, state, page=None):
    """Set the page's sure answers in code, have the filler set the rest, then check the page. Returns notes."""
    notes = []
    page = page or await asyncio.to_thread(form.read_page, L)
    todo = [p for p in state.items.values() if p.action == 'set' and p.sure]
    done = await asyncio.to_thread(form.apply, L, todo, page)
    page = await asyncio.to_thread(form.read_page, L)
    rep = form.check_report(state, page)
    left = [(p, 'page shows %s' % json.dumps(shown, ensure_ascii=False) if shown is not None else 'not found on the page')
            for p, shown in rep['mismatch'] if p.sure]
    left += [(p, 'only the screenshot shows this question: %s' % next((q.get('where', '') for q in state.questions if q['id'] == p.id), ''))
             for p in rep['unverified'] if p.id.startswith('v') and p.sure]
    left = [(p, why + ('; the command said: ' + ' / '.join(done[p.id])[:200] if p.id in done else '')) for p, why in left]
    name = 'filler-%d' % state.n
    if left and not rep['gone'] and L.counts[name] < MAX_FILLERS:
        L.counts[name] += 1
        brief = form.Brief({p.id: form.BriefItem(p.id, p.label, p.type, p.value) for p, _ in left})
        try:
            o = await _helper(L, 'filler', filler_message(L, state, left), name, brief)
            if o.status == 'stopped':
                notes.append('filler stopped: %s' % o.reason)
            notes += ['filler skipped %s: %s' % (s.id, s.why) for s in o.skipped]
            if o.new_questions:
                notes.append('new questions appeared: %s (call fill_page again)' % ', '.join(o.new_questions))
        except Exception as e:
            notes.append(_fail('filler', e))
    page = await asyncio.to_thread(form.read_page, L, True)  # this reading is saved for review
    state.report = form.check_report(state, page)
    shown = {p.id for p, _ in state.report['mismatch']}
    L.answered = [a for a in L.answered if a[0] != state.n] + [
        [state.n, p.label, p.value] for p in state.items.values() if p.action == 'set' and p.sure and p.id not in shown]
    return notes


def report(L, state, notes=()):
    """The page's state for the applicant, in short lines."""
    r = state.report
    items = list(state.items.values())
    ok = [p for p in items if p.action == 'set' and p.sure and p not in [m[0] for m in r.get('mismatch', [])]]
    out = ['form page %d (%s)' % (state.n, state.url),
           'set %d, kept %d, left empty %d (optional)' % (len(ok), sum(p.action == 'keep' for p in items), sum(p.action == 'skip' for p in items))]
    unsure = [p for p in items if p.action == 'set' and not p.sure]
    if unsure:
        out.append('UNSURE, not set yet (rule on each: accept, set or skip):')
        out += ['  [%s] %r -> %s (%s)' % (p.id, form.clip(p.label, 60), form.clip(form.quoted(p.value), 120), form.clip(p.why, 80)) for p in unsure]
    if state.problems:
        out.append('PROBLEMS:')
        out += ['  %d. [%s] %r - %s' % (i, k, form.clip(l, 60), form.clip(d, 150)) for i, (k, l, d) in enumerate(state.problems, 1)]
    if r.get('gone'):
        out.append('THE PAGE CHANGED since it was read (another step, or the navigator moved on): call fill_page again')
    if r.get('mismatch'):
        out.append('NOT SHOWN after setting:')
        out += ['  [%s] %r: wanted %s, page shows %s' % (p.id, form.clip(p.label, 50), form.clip(form.quoted(p.value), 80),
                                                         repr(form.clip(s, 80)) if s is not None else 'nothing (not on the page)')
                for p, s in r['mismatch']]
    for key, label in (('empty', 'REQUIRED, STILL EMPTY'), ('undecided', 'REQUIRED, NOT DECIDED (call fill_page again)')):
        if r.get(key):
            out.append('%s: %s' % (label, ', '.join('%r [%s]' % (form.clip(q.get('label', ''), 40), q['id']) for q in r[key][:8])))
    unver = [p for p in r.get('unverified', []) if not p.id.startswith('v')]
    if unver:
        out.append('cannot verify from the page code (look at a screenshot): ' + ', '.join(repr(form.clip(p.label, 40)) for p in unver[:6]))
    if r.get('messages'):
        out.append('PAGE MESSAGES: ' + form.clip(' | '.join(r['messages']), 300))
    if r.get('captcha'):
        out.append('CAPTCHA SHOWN: ' + form.clip(json.dumps(r['captcha'], ensure_ascii=False), 200))
    out += ['file slot %r: %s' % (l, ('shows ' + form.clip(s)) if s else 'empty') for l, s in r.get('files', [])]
    if state.notes or state.last_page:
        out.append('scout: last page %s; %s' % (state.last_page or 'unknown', form.clip(state.notes, 300)))
    out += list(notes)
    out.append('sessions: ' + ', '.join(k for k, s in L.sessions.items() if s.page == state.n or k == 'navigator'))
    out.append(clock_line(L))
    return '\n'.join(out)


async def fill_page(ctx: RunContext[tools.Run], notes: str = '', skip_simplify: bool = False) -> str:
    """Fill the form page that is open: Simplify autofill (once per page), the scout lists the questions, the decider
    answers the required ones, code sets the sure answers and the filler the rest, and code checks the page. Returns what
    was set, the UNSURE answers (not set until you rule on them), PROBLEMS, answers the page does not show, required
    fields still empty, the page's messages and file slots. notes: what the page shows or what went wrong (never what to
    answer). skip_simplify: on a page reloaded after it stopped responding. Call it again when the page changed."""
    L = listing_of(ctx)
    if not L.resume_pdf:
        return 'refused: call choose_resume first'
    if tools.clock_state(L) == 'OVER':
        return clock_line(L)
    try:
        return await _fill_page(L, notes, skip_simplify)
    except Exception as e:
        return _fail('fill_page', e)


async def _fill_page(L, notes, skip_simplify):
    page = await asyncio.to_thread(form.read_page, L)
    if not page['questions']:
        return 'no form questions on this page (%s): ask the navigator what it shows.\n%s' % (page.get('url', ''), clock_line(L))
    key = page_key(page)
    lines = []
    if not skip_simplify and key not in L.simplified:
        L.simplified.add(key)
        code, text = await asyncio.to_thread(tools.browse, L, 'simplify_autofill', '--wait', 5, '--done-timeout', 75, timeout=110)
        last = [l for l in text.strip().splitlines() if l.strip()][-1:] or ['']
        lines.append('simplify: %s' % ('autofilled' if code == 0 else 'exit %s: %s' % (code, form.clip(last[0], 120))))
        if 'STUCK' in text:
            lines.append('simplify hung and may have locked the form: have the navigator reload the page, then fill_page with skip_simplify')
        page = await asyncio.to_thread(form.read_page, L)
    if L.page is None or page_key(page) != L.page.key:
        L.pages += 1
    await asyncio.to_thread(form.add_dropdown_options, page, L)
    before = form.values(page)
    scout, note = await run_scout(L, page)
    if note:
        lines.append(note)
    after_page = await asyncio.to_thread(form.read_page, L)
    after = form.values(after_page)
    changed = [k for k in before if k in after and before[k] != after[k]]
    if changed:
        lines.append('the scout changed %s (they are set again below if needed)' % ', '.join(changed[:6]))
    for q in after_page['questions']:  # keep the option lists read before
        old = next((x for x in page['questions'] if x['id'] == q['id']), None)
        if old and old.get('options') and not q.get('options'):
            q['options'], q['options_note'] = old['options'], old.get('options_note', '')
    questions = merge_scout(after_page, scout)
    return await decide_and_fill(L, after_page, questions, notes, lines, scout)


async def decide_and_fill(L, page, questions, notes='', lines=None, scout=None):
    lines = list(lines or [])
    msg = form.decider_message(L, page, questions, notes, ruling_lines(L))
    try:
        out = await _helper(L, 'decider', msg, 'decider-%d' % L.pages)
    except Exception as e:
        return _fail('fill_page (decider)', e)
    items, problems = plan_from(questions, out)
    state = form.PageState(L.pages, page.get('url', ''), page_key(page), questions, items, problems)
    if scout is not None:
        state.notes, state.last_page = scout.notes, scout.last_page
    elif L.page is not None and L.page.key == state.key:
        state.notes, state.last_page = L.page.notes, L.page.last_page
    apply_rulings(L, state)
    forced = form.force_documents(state.items, page, state.problems)
    if forced:
        lines.append('set the file for %s by rule' % ', '.join(map(repr, forced)))
    L.page = state
    lines += await fill(L, state, page)
    return report(L, state, lines)


async def rule(ctx: RunContext[tools.Run], rulings: list[Ruling]) -> str:
    """Rule on this page's UNSURE answers and PROBLEMS (ids from the last report): accept the proposed value, set your
    own value (a fact from the profile, resume or posting; never a guess), or skip. Applied and checked like fill_page."""
    L = listing_of(ctx)
    state = L.page
    if state is None:
        return 'refused: no form page was filled yet'
    msgs = []
    for r in rulings:
        p = state.items.get(r.question)
        if p is None:  # a problem named by its label, or a question the decider left out
            q = next((q for q in state.questions if q['id'] == r.question or norm_label(q.get('label')) == norm_label(r.question)), None)
            if q is None:
                msgs.append('no question %r on this page' % r.question)
                continue
            p = state.items[q['id']] = form.Planned(q['id'], q.get('label', ''), q.get('type', ''), 'skip')
        if r.action == 'skip':
            p.action, p.sure = 'skip', True
        else:
            p.action, p.sure = 'set', True
            if r.action == 'set':
                p.value, p.why = r.value, 'ruled by the applicant'
        L.rulings[norm_label(p.label)] = (p.action, p.value if p.action == 'set' else None)
        state.problems = [x for x in state.problems if norm_label(x[1]) != norm_label(p.label)]
    try:
        msgs += await fill(L, state)
    except Exception as e:
        return _fail('rule', e)
    return report(L, state, msgs)


async def ask(ctx: RunContext[tools.Run], session: str, message: str) -> str:
    """Continue a helper's conversation (a session name from the last report: scout-N, decider-N, filler-N, tailor)
    with a follow-up question or instruction; at most 3 per session. A decider's new answers replace its earlier ones
    and are applied; a filler's follow-up is checked again. Use navigate for the navigator."""
    L = listing_of(ctx)
    s = L.sessions.get(session)
    if s is None:
        return 'refused: no session %r (sessions: %s)' % (session, ', '.join(L.sessions))
    if s.role == 'navigator':
        return 'refused: use navigate for the navigator'
    agents = _agents()
    if s.asks >= agents.MAX_ASKS:
        return 'refused: %s was asked %d times already' % (session, agents.MAX_ASKS)
    state = L.page
    brief = None
    if s.role == 'filler' and state is not None:
        brief = form.Brief({p.id: form.BriefItem(p.id, p.label, p.type, p.value) for p in state.items.values() if p.action == 'set'})
    try:
        o = await agents.run_helper(L, s.role, message, session, brief)
    except Exception as e:
        return _fail('ask', e)
    if s.role == 'decider' and state is not None and s.page == state.n:
        items, problems = plan_from(state.questions, o)
        state.items.update(items)
        state.problems = problems
        apply_rulings(L, state)
        try:
            notes = await fill(L, state)
        except Exception as e:
            return _fail('ask', e)
        return report(L, state, notes)
    if s.role == 'filler' and state is not None:
        state.report = form.check_report(state, await asyncio.to_thread(form.read_page, L, True))
        return json.dumps(o.model_dump(), ensure_ascii=False) + '\n' + report(L, state)
    return json.dumps(o.model_dump(), ensure_ascii=False)


def open_items(L):
    """What stops a Submit: answers not shown, required fields empty or undecided, unsure answers not ruled on, problems."""
    state = L.page
    if state is None:
        return ['no form page was filled']
    r = state.report or {}
    out = []
    if r.get('gone'):
        out.append('the page changed since it was filled: call fill_page')
    out += ['not shown: %r' % p.label for p, _ in r.get('mismatch', [])]
    out += ['required and empty: %r' % q.get('label', '') for q in r.get('empty', []) + r.get('undecided', [])]
    out += ['unsure, not ruled on: %r' % p.label for p in state.items.values() if p.action == 'set' and not p.sure]
    out += ['%s: %r' % (k, l) for k, l, d in state.problems if k in STOP_KINDS]
    return out


async def submit(ctx: RunContext[tools.Run]) -> str:
    """Submit the application, on its last page, once every required answer is set and checked. Code checks the page
    first and refuses while anything is open. Then it writes the PENDING record and the navigator presses the form's
    Submit control once and reports: submitted (confirmation seen), validation_errors or not_confirmed."""
    L = listing_of(ctx)
    left = open_items(L)
    if left:
        return 'refused: not ready to submit:\n' + '\n'.join('- ' + x for x in left[:12])
    files = (L.page.report or {}).get('files') or []
    if files and not any(s for _, s in files):
        return 'refused: no file slot shows the resume'
    if not L.pending:
        r = L.row
        code, text = tools.script(L, 'record.py', 'write', 'PENDING', '--url-key', r.get('url', ''), '--role-key', r.get('rk', ''),
                                  '--reason', 'submitting', timeout=60)
        if code != 0:
            return 'submit FAILED: the PENDING record could not be written: ' + trim(text, 300)
        L.pending = True
    L.submit_ok = True
    try:
        return await navigate(ctx, 'The applicant approved Submit. Press the form\'s own Submit control once, then read the '
                                   'page and report: submitted when a confirmation is shown (quote it), validation_errors '
                                   'when the form shows errors (quote them), or not_confirmed.')
    finally:
        L.submit_ok = False


def applicant_look(ctx: RunContext[tools.Run]):
    """Screenshot of the visible part of the page."""
    return browser_tools.look(ctx)


applicant_look.__name__ = 'look'

TOOLSETS = {'applicant': [navigate, read_posting, choose_resume, fill_page, rule, ask, applicant_look, submit]}
