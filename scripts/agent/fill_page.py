#!/usr/bin/env python3
"""fill_page: the applicant's tool that fills in one form page with two helper agents, then checks the result in code.

  1. read the page (cdp_dom.py --json --answers) and the options of dropdowns that list none
  2. the answerer agent (prompts/answerer_prompt.md) decides every answer from the profile, resume, posting and page; no browser
  3. the driver agent (prompts/driver_prompt.md) sets those answers on the page with cdp_act.py; it chooses nothing
  4. read the page again and compare each decided value with the shown one; mismatches go back to the driver (twice at most)
  5. return a short report: counts, the numbered problems, what could not be verified, empty required questions, the file slot

The helpers start fresh on every call, share the applicant's usage (usage=ctx.usage) and write into its run log, tagged
[answerer] / [driver]. They never get more time or requests than the applicant has left. The browser scripts run through
FillDeps.runner, so the selftests can fake the page.

Question ids: a question with its own control is named by that control's ref. A group (radios, a checkbox group, a row of
buttons) has no control of its own: it is named `g:` plus its first option's ref, and its options carry their refs.
"""
import asyncio
import dataclasses
import json
import os
import re
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import llm  # noqa: E402  (sets the pydantic-ai environment before it is imported)
import tools  # noqa: E402
from answers import norm, same_answer  # noqa: E402  (the same matching cdp_act.py uses)
from pydantic_ai import RunContext, UsageLimits  # noqa: E402

FIX_ROUNDS = 2          # extra driver rounds for answers the page does not show
MAX_LISTED = 12         # dropdowns whose options are read
MAX_OPTIONS = 60        # options kept per dropdown
MAX_POSTING = 12000     # characters of the posting given to the answerer
JSON_LIMIT = 400000     # characters of inspector output kept
RESERVE_SECONDS = 90    # time left for the applicant to finish after fill_page
MIN_HELPER_SECONDS = 20
DROPDOWN_TYPES = ('dropdown', 'select', 'combobox')   # picked from a list
CHOICE_TYPES = ('radio', 'checkbox', 'buttons', 'select')  # the options show which are selected
YES = ('yes', 'true', 'checked', 'check', 'on', '1')
OFF = ('no', 'false', 'unchecked', 'uncheck', 'off', '0')
HIDDEN_VALUE = '[not recorded]'   # a value the inspector never reads (password, code, ID number)
OK, MISMATCH, UNVERIFIED = 'ok', 'mismatch', 'unverified'
REF_LINE = re.compile(r'^\s+((?:f\d+:)?e\d+) \| (.*)$')
COUNT_LINE = re.compile(r'^options \((\d+)\)')


def default_runner(argv, timeout=120):
    """Run a command without a shell: (stdout, stderr, exit code), with room for the inspector's JSON."""
    return tools.run(argv, timeout, limit=JSON_LIMIT)


@dataclasses.dataclass
class FillDeps:
    """What the tool needs besides the model's arguments."""
    task: str = ''                  # the applicant's task message
    row: dict = dataclasses.field(default_factory=dict)  # the listing (company, title, country, ...)
    variant: str = ''               # 'retry': the helpers use the retry model too
    models: dict = dataclasses.field(default_factory=dict)  # role -> model, to replace the configured one (selftests)
    log: object = None              # the run's agent_log.RunLog
    runner: object = None           # runner(argv, timeout) -> (stdout, stderr, exit code)
    deadline: float = 0             # time.monotonic() at which the applicant's run ends (0: no limit)
    request_limit: int = 0          # the applicant's request limit (0: none)


class OutOfBudget(Exception):
    """The applicant has too little time or too few requests left to run a helper."""


# ---- running the browser scripts ---------------------------------------------------------------------------------------

def seconds_left(deps):
    return (deps.deadline - time.monotonic()) if deps.deadline else 1e9


def run_script(deps, name, *args, timeout=60):
    """Run a browser script (a name from config.script) and return (stdout, stderr, exit code)."""
    return deps.runner(['python3', config.script(name)] + [str(a) for a in args], max(5, min(timeout, seconds_left(deps))))


def json_line(text):
    """The last line of text that is a JSON object, as a dict, else None."""
    for line in reversed((text or '').splitlines()):
        if line.startswith('{'):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def read_page(deps, save=False):
    """The page as a dict from cdp_dom.py --json --answers (a snapshot is saved for review only when save is set).
    Raises RuntimeError with what went wrong."""
    out, err, code = run_script(deps, 'cdp_dom.py', '--json', '--answers', *([] if save else ['--no-save']), timeout=120)
    page = json_line(out)
    if page is None:
        raise RuntimeError('the page could not be read (exit %s): %s' % (code, (err or out or '').strip()[-300:]))
    if page.get('error'):
        raise RuntimeError('the page could not be read: %s' % page['error'])
    return prepare(page)


def prepare(page):
    """Give every question an id and drop the ones nobody can answer: trap fields, and questions without any control."""
    keep = []
    for q in page.get('questions') or []:
        first = next((o['ref'] for o in q.get('options') or [] if o.get('ref')), '')
        q['id'] = q.get('ref') or ('g:' + first if first else '')
        if q['id'] and not q.get('trap'):
            keep.append(q)
    page['questions'] = keep
    return page


def parse_options(out):
    """([{ref, text}], total count, list left open) from `cdp_act.py dropdown --list --json`; the printed text form
    (an `options (N):` line, then `  <ref> | <text>` lines) is read too."""
    d = json_line(out)
    if d is not None and 'options' in d:
        return [{'ref': o['ref'], 'text': o['text']} for o in d['options']][:MAX_OPTIONS], int(d.get('n') or 0), bool(d.get('left_open'))
    opts, n = [], 0
    for line in (out or '').splitlines():
        m = REF_LINE.match(line)
        if m and not any(o['ref'] == m.group(1) for o in opts):
            opts.append({'ref': m.group(1), 'text': m.group(2).strip()})
        c = COUNT_LINE.match(line)
        n = int(c.group(1)) if c else n
    return opts[:MAX_OPTIONS], max(n, len(opts)), 'the list is left open' in (out or '')


def add_dropdown_options(page, deps):
    """Fill in `options` of dropdown and combobox questions that list none, by opening each one. A native select lists
    its own. Only the texts are kept: an option's ref is gone once the list is closed again."""
    todo = [q for q in page['questions'] if q.get('type') in DROPDOWN_TYPES and q['type'] != 'select' and not q.get('options')]
    for q in todo[:MAX_LISTED]:
        out, err, code = run_script(deps, 'cdp_act.py', 'dropdown', '--ref', q['ref'], '--list', '--json')
        opts, n, left_open = parse_options(out)
        if left_open:  # close the list again
            run_script(deps, 'cdp_act.py', 'key', 'Escape', timeout=30)
        if code != 0 and not opts:
            continue
        q['options'] = [{'text': o['text']} for o in opts]
        q['options_note'] = ('%d options, first %d shown; the rest are found by typing a few letters' % (n, len(opts))
                             if n > len(opts) else 'no options listed; a search box: type a few letters to find one' if not opts else '')


# ---- context for the answerer ----------------------------------------------------------------------------------------

def read_file(path, limit=60000):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read(limit)
    except OSError:
        return ''


def posting_text():
    """The posting text saved for the current attempt (attempt.py posting), or ''."""
    try:
        import attempt
        aid = attempt.current_id()
        return read_file(os.path.join(attempt.folder(aid), 'posting.txt'), MAX_POSTING) if aid else ''
    except Exception:
        return ''


def resume_text():
    try:
        import portfolio
        return portfolio.resume_text() or ''
    except Exception:
        return ''


def compact_question(q):
    """The fields of a question the helpers need (empty ones left out). Options of a group carry their refs."""
    out = {'ref': q['id']}
    out.update({k: q[k] for k in ('label', 'type', 'required', 'filled', 'invalid', 'multiple', 'value', 'options_note')
                if q.get(k) not in (None, '', [], False)})
    if q.get('options'):
        out['options'] = [dict({k: o[k] for k in ('ref', 'text') if o.get(k)},
                               **({'selected': True} if o.get('selected') else {'selected': 'unknown'} if o.get('selected', False) is None else {}))
                          for o in q['options']]
    return out


def answerer_message(page, deps, graduation_date, resume_pdf, notes):
    import portfolio
    row = deps.row
    parts = ['Country: %s' % row.get('country', ''), 'Company: %s' % row.get('company', ''), 'Role: %s' % row.get('title', ''),
             'Graduation date for this application: %s' % graduation_date, 'Resume PDF to upload: %s' % resume_pdf,
             'Page: %s (%s)' % (page.get('title', ''), page.get('url', ''))]
    if notes:
        parts.append('Notes from the navigator: %s' % notes)
    parts += ['', 'QUESTIONS (JSON):', json.dumps([compact_question(q) for q in page['questions']], ensure_ascii=False)]
    if page.get('errors'):
        parts += ['', 'Messages shown on the page: %s' % ' | '.join(map(str, page['errors']))]
    parts += ['', 'APPLICANT PROFILE:', read_file(portfolio.PROFILE) or '(missing)', '', 'RESUME (plain text):', resume_text() or '(missing)']
    post = posting_text()
    parts += ['', 'JOB POSTING:', post or '(not saved)']
    return '\n'.join(parts)


# ---- running a helper ------------------------------------------------------------------------------------------------

async def run_helper(role, message, ctx):
    """Run the answerer or driver once on a fresh context and return its typed output. Its requests count against the
    applicant's usage and never exceed what the applicant has left; its time never exceeds the run's time left."""
    import roles
    deps = ctx.deps
    requests, seconds = roles.LIMITS[role]
    if deps.request_limit:  # keep two requests for the applicant's own final answer
        requests = min(requests, deps.request_limit - ctx.usage.requests - 2)
    seconds = min(seconds, seconds_left(deps) - RESERVE_SECONDS)
    if requests < 3:
        raise OutOfBudget('out of model requests for this run')
    if seconds < MIN_HELPER_SECONDS:
        raise OutOfBudget('out of time for this run')
    model, settings = (deps.models[role], None) if role in deps.models else llm.model_for(role, deps.variant)
    agent = roles.build_agent(role, model, settings, deps.variant)
    limits = UsageLimits(request_limit=ctx.usage.requests + requests)

    async def go():
        async with agent.iter(message, deps=deps, usage=ctx.usage, usage_limits=limits) as run:
            async for node in run:
                if deps.log:
                    deps.log.node(node, agent=role)
        return run.result.output
    try:
        return await asyncio.wait_for(go(), seconds)
    except asyncio.TimeoutError:
        raise OutOfBudget('the %s ran out of time (%d s)' % (role, seconds))


def describe(e):
    return str(e)[:300] if isinstance(e, OutOfBudget) else '%s: %s' % (type(e).__name__, str(e)[:300])


# ---- comparing what was decided with what the page shows ---------------------------------------------------------------

def loose(text):
    return re.sub(r'[^a-z0-9]', '', norm(text))


def selected_texts(q):
    return [o['text'] for o in q.get('options') or [] if o.get('selected')]


def shown_value(q):
    """What a question shows now: the chosen options of a choice, a plain checkbox as checked or nothing, else its value."""
    if q.get('type') in CHOICE_TYPES and q.get('options'):
        return '\n'.join(selected_texts(q))
    if q.get('type') == 'checkbox':
        return 'checked' if q.get('filled') else ''
    return str(q.get('value') or '')


def judge(want, q):
    """OK when the page shows the wanted value, MISMATCH when it does not, UNVERIFIED when the page cannot tell
    (a value the inspector never reads, or buttons that show no selected state)."""
    want, kind, opts = str(want or ''), q.get('type'), q.get('options') or []
    if q.get('value') == HIDDEN_VALUE:
        return UNVERIFIED
    if kind == 'checkbox' and not opts:  # one checkbox: a yes value ticks it, an empty or no value clears it
        on, off = norm(want) in YES, not want.strip() or norm(want) in OFF
        return OK if (on and q.get('filled')) or (off and not q.get('filled')) else MISMATCH
    shown = shown_value(q)
    if kind == 'file':  # a file question shows the attached file's name
        return OK if want.strip() and loose(os.path.basename(want.replace('\\', '/'))) in loose(shown) else MISMATCH
    if not want.strip():  # clearing a field: it must show nothing
        return OK if not shown else MISMATCH
    picks = [p.strip() for p in want.splitlines() if p.strip()]
    if kind in CHOICE_TYPES and opts:  # exactly the wanted options are selected
        if any(o.get('selected') is None for o in opts) and not selected_texts(q):
            return UNVERIFIED
        return OK if {norm(p) for p in picks} == {norm(t) for t in selected_texts(q)} else MISMATCH
    return OK if all(same_answer(shown, [p]) or (loose(p) and loose(p) == loose(shown)) for p in picks) else MISMATCH


def lookup(page, want_ref, label=''):
    """The question with that id on the page, else (the page was drawn again) the only one with the same label."""
    for q in page['questions']:
        if q['id'] == want_ref:
            return q
    same = [q for q in page['questions'] if label and norm(q.get('label')) == norm(label)]
    return same[0] if len(same) == 1 else None


def check(setting, page):
    """[(answer, question or None, verdict)] for every answer {id: Answer} that is to be set."""
    out = []
    for ref, a in setting.items():
        q = lookup(page, ref, a.label)
        out.append((a, q, judge(a.value, q) if q else MISMATCH))
    return out


# ---- the driver --------------------------------------------------------------------------------------------------------

def driver_row(a, q, shows=None):
    """One field for the driver. A group's rows also carry the refs of the options to pick (those whose text is the value)."""
    row = {'ref': q['id'], 'label': a.label or q.get('label', ''), 'type': q.get('type', ''), 'set_to': a.value}
    if q.get('multiple'):
        row['multiple'] = True
    if q.get('options'):
        row['options'] = [{k: o[k] for k in ('ref', 'text') if o.get(k)} for o in q['options']]
        if q['type'] in CHOICE_TYPES and q['type'] != 'select':
            picks = {norm(p) for p in a.value.splitlines()}
            row['option_refs'] = [o['ref'] for o in q['options'] if norm(o['text']) in picks and o.get('ref')]
    if shows is not None:
        row['page_shows_now'] = shows
    return row


def driver_message(rows, notes, retry=False):
    head = 'Set these fields on the open page' + (' (the page did not show these values after the last try)' if retry else '') + '.'
    return '\n'.join([head] + (['Notes from the navigator: ' + notes] if notes else []) + [json.dumps(rows, ensure_ascii=False)])


def clip(text, n=70):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + '...'


# ---- the tool ----------------------------------------------------------------------------------------------------------

async def fill_page(ctx: RunContext[FillDeps], graduation_date: str, resume_pdf: str, notes: str = '') -> str:
    """Fill in the form page that is open in the browser, and return a short report. It reads the page, has an answerer
    decide every answer from the profile, resume and posting, has a driver set them, then checks what the page shows.
    graduation_date: the graduation date chosen for this application (e.g. "May 2028"). resume_pdf: the path of the
    resume PDF to upload. notes: anything the helpers should know about this page (optional). Call it on each page
    that shows form fields, after simplify_autofill.py; call it again on the same page after fixing something."""
    deps = ctx.deps
    try:
        page = await asyncio.to_thread(read_page, deps)
        if not page['questions']:
            return 'fill_page: no form questions on this page (url %s). Look at the page with cdp_dom.py.' % page.get('url', '')
        await asyncio.to_thread(add_dropdown_options, page, deps)
        labels = {q['id']: q.get('label', '') for q in page['questions']}
        ids = set(labels)
        plan = await run_helper('answerer', await asyncio.to_thread(answerer_message, page, deps, graduation_date, resume_pdf, notes), ctx)
    except Exception as e:
        return 'fill_page FAILED before filling%s: %s' % (' (out of time)' if isinstance(e, OutOfBudget) else '', describe(e))
    for a in plan.answers:
        a.label = a.label or labels.get(a.ref, '')
    sets = {a.ref: a for a in plan.answers if a.action == 'set'}
    unknown = [a for ref, a in sets.items() if ref not in ids]  # the answerer named a question that is not on the page
    setting = {ref: a for ref, a in sets.items() if ref in ids}
    owner, results, diffs, stopped = {}, {}, None, ''
    res = check(setting, page)  # values the page already shows need no work
    for rnd in range(1 + FIX_ROUNDS):
        # every answer the page does not show goes to the driver; one it cannot show at all is tried once, never again
        todo = [(a, q) for a, q, v in res if q and (v == MISMATCH or (v == UNVERIFIED and rnd == 0))]
        if not todo:
            break
        owner = {q['id']: a.ref for a, q in todo}
        rows = [driver_row(a, q, (diffs or {}).get(a.ref)) for a, q in todo]
        try:
            out = await run_helper('driver', driver_message(rows, notes, diffs is not None), ctx)
            results.update({owner.get(r.ref, r.ref): '%s: %s' % (r.status, r.note) for r in out.results})
            page = await asyncio.to_thread(read_page, deps)
        except Exception as e:  # keep what was done and report it
            stopped = 'the driver stopped (%s)' % describe(e)
            break
        res = check(setting, page)
        diffs = {a.ref: shown_value(q) if q else '(the field is no longer on the page)' for a, q, v in res if v == MISMATCH}
    try:  # the last read of the page is the one saved for review
        page = await asyncio.to_thread(read_page, deps, True)
        res = check(setting, page)
    except Exception:
        pass
    return report(plan, ids, unknown, res, results, page, stopped)


def report(plan, ids, unknown, res, results, page, stopped=''):
    """The short text the applicant reads (about 15 lines)."""
    left = [(a, q) for a, q, v in res if v == MISMATCH]
    unsure = [(a, q) for a, q, v in res if v == UNVERIFIED]
    counts = {k: sum(a.action == k for a in plan.answers) for k in ('set', 'keep', 'skip')}
    lines = ['fill_page: set %d, kept %d, skipped %d; %d answers not shown on the page' % (counts['set'], counts['keep'], counts['skip'], len(left))]
    if stopped:
        lines.append('NOTE: %s; what was set before stays on the page. Call fill_page again, or inspect the page.' % stopped)
    problems = ['[%s] %r - %s' % (p.kind, p.label, clip(p.detail, 150)) for p in plan.problems]
    problems += ['[answerer error] %r - the answer names a question that is not on the page (ref %s)' % (a.label, a.ref) for a in unknown]
    for a, q in left:
        note = results.get(a.ref)
        problems.append("[mismatch] %r - wanted %r, page shows %r%s" % (
            a.label or (q or {}).get('label', a.ref), clip(a.value), clip(shown_value(q)) if q else 'nothing',
            (' (driver: %s)' % clip(note, 90)) if note else ''))
    if problems:
        lines.append('problems:')
        lines += ['%d. %s' % (i, p) for i, p in enumerate(problems, 1)]
    if unsure:
        lines.append('cannot verify (the page does not show the value; look at a screenshot, do not retry): '
                     + ', '.join(repr(a.label or q.get('label', a.ref)) for a, q in unsure[:6]))
    for q in [q for q in page['questions'] if q.get('type') == 'file'][:3]:
        lines.append('file slot %r: %s' % (q.get('label', ''), ('shows ' + clip(shown_value(q))) if shown_value(q) else 'empty'))
    new = [q for q in page['questions'] if q['id'] not in ids and q.get('required') and not q.get('filled')]
    if new:
        lines.append('new required questions appeared after filling (call fill_page again): ' + ', '.join(repr(q.get('label', q['id'])) for q in new[:6]))
    empty = [q for q in page['questions'] if q.get('required') and not q.get('filled') and q['id'] in ids]
    if empty:
        lines.append('required but still empty: ' + ', '.join(repr(q.get('label', q['id'])) for q in empty[:8]))
    if page.get('errors'):
        lines.append('page messages: ' + clip(' | '.join(map(str, page['errors'])), 300))
    if page.get('captcha'):
        lines.append('captcha: ' + clip(json.dumps(page['captcha'], ensure_ascii=False), 200))
    return '\n'.join(lines)
