#!/usr/bin/env python3
"""The navigator's two page tools: decide_answers (an answerer agent decides) and check_answers (plain code checks).

decide_answers: read the page (cdp_dom.py --json --answers) and the options of dropdowns that list none; the answerer
agent (prompts/answerer_prompt.md) decides every answer from the profile, resume, posting and page, with no browser; the
documents on hand are applied by rule; answers the page already shows are dropped. It returns, for each field to set,
the cdp_act.py commands that set it, ready to run (values shell-quoted) as one shell block that names each field
before its commands and stops at the first failure, then counts and numbered problems, and keeps
the plan (every answer, with its label and type) for the page it was made for.
check_answers: read the page again and compare it with that plan; no model. A page that no longer holds the planned
fields is reported as changed, not compared.

The answerer starts fresh on every call, shares the applicant's usage (usage=ctx.usage) and writes into its run log,
tagged [answerer]. It never gets more time or requests than the applicant has left. The browser scripts run through
FillDeps.runner, so the selftests can fake the page.

Question ids: a question with its own control is named by that control's ref. A group (radios, a checkbox group, a row of
buttons) has no control of its own: it is named `g:` plus its first option's ref, and its options carry their refs.
"""
import asyncio
import dataclasses
import json
import os
import re
import shlex
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import llm  # noqa: E402  (sets the pydantic-ai environment before it is imported)
import tools  # noqa: E402
from answers import norm, same_answer  # noqa: E402  (the same matching cdp_act.py uses)
from pydantic_ai import RunContext, UsageLimits  # noqa: E402

COMMAND_SECONDS = 30    # time suggested per printed command
MAX_LISTED = 12         # dropdowns whose options are read
MAX_OPTIONS = 60        # options kept per dropdown
MAX_POSTING = 12000     # characters of the posting given to the answerer
JSON_LIMIT = 400000     # characters of inspector output kept
RESERVE_SECONDS = 90    # time left for the applicant to finish after decide_answers
MIN_ANSWERER_SECONDS = 20
LISTED_TYPES = ('dropdown', 'combobox')   # picked from a list that opens (a native select lists its own options)
CHOICE_TYPES = ('radio', 'checkbox', 'buttons', 'select')  # the options show which are selected
YES = ('yes', 'true', 'checked', 'check', 'on', '1')
OFF = ('no', 'false', 'unchecked', 'uncheck', 'off', '0')
HIDDEN_VALUE = '[not recorded]'   # a value the inspector never reads (password, code, ID number)
OK, MISMATCH, UNVERIFIED = 'ok', 'mismatch', 'unverified'
REF_LINE = re.compile(r'^\s+((?:f\d+:)?e\d+) \| (.*)$')
COUNT_LINE = re.compile(r'^options \((\d+)\)')


def default_runner(argv, timeout=120):
    """Run a command without a shell: (stdout, stderr, exit code), with room for the inspector's JSON."""
    return tools.run(argv, timeout, limit=JSON_LIMIT, save=False)


@dataclasses.dataclass
class FillDeps:
    """What the tool needs besides the model's arguments."""
    task: str = ''                  # the applicant's task message
    row: dict = dataclasses.field(default_factory=dict)  # the listing (company, title, country, ...)
    variant: str = ''               # 'retry': the answerer uses the retry model too
    models: dict = dataclasses.field(default_factory=dict)  # role -> model, to replace the configured one (selftests)
    log: object = None              # the run's agent_log.RunLog
    runner: object = None           # runner(argv, timeout) -> (stdout, stderr, exit code)
    deadline: float = 0             # time.monotonic() at which the applicant's run ends (0: no limit)
    request_limit: int = 0          # the applicant's request limit (0: none)
    plan: object = None             # the latest Plan, which check_answers verifies


@dataclasses.dataclass
class Planned:
    """One answer of the plan, with what check_answers needs to find its question again."""
    ref: str
    label: str
    type: str
    action: str     # set, keep or skip
    value: str = ''


@dataclasses.dataclass
class Plan:
    url: str
    items: dict     # question id -> Planned (every answer, not only the ones to set)


class OutOfBudget(Exception):
    """The applicant has too little time or too few requests left to run the answerer."""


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
        opts = q.get('options') or []
        if q.get('type') == 'select' and len(opts) > MAX_OPTIONS:  # keep the chosen ones, so the page can still be read
            q['options'] = opts[:MAX_OPTIONS] + [o for o in opts[MAX_OPTIONS:] if o.get('selected')]
            q['options_note'] = '%d options, first %d shown; any other option is chosen by its exact text' % (len(opts), MAX_OPTIONS)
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
    todo = [q for q in page['questions'] if q.get('type') in LISTED_TYPES and not q.get('options')]
    for q in todo[:MAX_LISTED]:
        out, err, code = run_script(deps, 'cdp_act.py', 'dropdown', '--ref', q['ref'], '--list', '--json')
        opts, n, left_open = parse_options(out)
        if left_open:  # close the list again; Escape would also close the popup the field sits in
            run_script(deps, 'cdp_act.py', *(('click', '--ref', q['ref']) if q.get('popup') else ('key', 'Escape')), timeout=30)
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
    """The fields of a question the answerer needs (empty ones left out). Options of a group carry their refs."""
    out = {'ref': q['id']}
    if q.get('type') == 'date':
        out['format'] = 'YYYY-MM-DD'  # what a native date input takes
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
    parts += ['', 'FILES ON HAND (paths only):', '- resume: %s' % resume_pdf]
    parts += ['- %s: %s' % kv for kv in portfolio.documents().items()]
    parts.append('')
    if notes:
        parts.append('Notes from the navigator: %s' % notes)
    parts += ['', 'QUESTIONS (JSON):', json.dumps([compact_question(q) for q in page['questions']], ensure_ascii=False)]
    if page.get('errors'):
        parts += ['', 'Messages shown on the page: %s' % ' | '.join(map(str, page['errors']))]
    parts += ['', 'APPLICANT PROFILE:', read_file(portfolio.PROFILE) or '(missing)', '', 'RESUME (plain text):', resume_text() or '(missing)']
    post = posting_text()
    parts += ['', 'JOB POSTING:', post or '(not saved)']
    return '\n'.join(parts)


def force_documents(plan, page):
    """A required file question that names a document we have on hand must be set to that file, whatever the answerer
    decided (it skipped, or called the file missing). Changes plan in place; returns the labels it changed."""
    import portfolio
    import agents
    have, changed = portfolio.documents(), []
    for q in page['questions']:
        name = portfolio.document_for(q.get('label')) if q.get('type') == 'file' and q.get('required') else ''
        if name not in have:
            continue
        a = next((a for a in plan.answers if a.ref == q['id']), None)
        if a and a.action == 'set' and a.value == have[name]:
            continue
        if a is None:
            a = agents.Answer(ref=q['id'], action='skip')
            plan.answers.append(a)
        a.action, a.value, a.label, a.why = 'set', have[name], a.label or q.get('label', ''), 'rule: required %s slot' % name
        plan.problems = [p for p in plan.problems if norm(p.label) != norm(q.get('label'))]
        changed.append(q.get('label', ''))
    return changed


# ---- running the answerer ----------------------------------------------------------------------------------------------

async def run_answerer(role, message, ctx):
    """Run the answerer once on a fresh context and return its typed output. Its requests count against the
    applicant's usage and never exceed what the applicant has left; its time never exceeds the run's time left."""
    import agents
    deps = ctx.deps
    requests, seconds = agents.LIMITS[role]
    if deps.request_limit:  # keep two requests for the applicant's own final answer
        requests = min(requests, deps.request_limit - ctx.usage.requests - 2)
    seconds = min(seconds, seconds_left(deps) - RESERVE_SECONDS)
    if requests < 3:
        raise OutOfBudget('out of model requests for this run')
    if seconds < MIN_ANSWERER_SECONDS:
        raise OutOfBudget('out of time for this run')
    model, settings = (deps.models[role], None) if role in deps.models else llm.model_for(role, deps.variant)
    agent = agents.build_agent(role, model, settings, deps.variant)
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


def picks_of(value):
    return [p.strip() for p in str(value or '').splitlines() if p.strip()]


def selected_texts(q):
    return [o['text'] for o in q.get('options') or [] if o.get('selected')]


def shown_value(q):
    """What a question shows now: the chosen options of a choice, a plain checkbox as checked or nothing, else its value."""
    if q.get('type') in CHOICE_TYPES and q.get('options'):
        return '\n'.join(selected_texts(q))
    if q.get('type') == 'checkbox':
        return 'checked' if q.get('filled') else ''
    return str(q.get('value') or '')


DATE_ISO = re.compile(r'^(\d{4})-(\d{1,2})-(\d{1,2})$')
DATE_US = re.compile(r'^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$')


def date_parts(text, digits=False):
    """(year, month, day) of a text that is one whole date (2028-05-01, 05/01/2028; with digits also 20280501 or
    05012028), else None."""
    t = str(text or '').strip()
    m = DATE_ISO.match(t)
    if m:
        return tuple(int(x) for x in m.groups())
    m = DATE_US.match(t)
    if m:
        return int(m.group(3)), int(m.group(1)), int(m.group(2))
    if digits and re.fullmatch(r'\d{8}', t):
        if t[:2] in ('19', '20') and 1 <= int(t[4:6]) <= 12:
            return int(t[:4]), int(t[4:6]), int(t[6:])
        return int(t[4:]), int(t[:2]), int(t[2:4])
    return None


def same_date(want, shown, kind=''):
    """True when both texts are the same whole date, whatever the format. Digits alone count as a date only for a
    date input or when the other text is written as a date."""
    a, b = date_parts(want), date_parts(shown)
    if not (a or b) and kind != 'date':
        return False
    a, b = a or date_parts(want, True), b or date_parts(shown, True)
    return bool(a and b and a == b)


def same_text(want, shown, kind=''):
    """A plain field shows the wanted text: the same letters and digits, or the same date. A long text may be cut by the
    inspector (it reads 300 characters): then the wanted text must start with what is shown."""
    lw, ls = loose(want), loose(shown)
    return (norm(want) == norm(shown) or bool(lw and lw == ls) or (len(str(shown)) >= 299 and bool(ls) and lw.startswith(ls))
            or same_date(want, shown, kind))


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
    picks = picks_of(want)
    if kind in CHOICE_TYPES and opts:  # exactly the wanted options are selected
        if any(o.get('selected') is None for o in opts) and not selected_texts(q):
            return UNVERIFIED
        return OK if {norm(p) for p in picks} == {norm(t) for t in selected_texts(q)} else MISMATCH
    if kind in LISTED_TYPES:  # a list shows its pick, possibly with more words (a code, a country in brackets)
        return OK if all(same_answer(shown, [p]) or (loose(p) and loose(p) == loose(shown)) for p in picks) else MISMATCH
    return OK if same_text(want, shown, kind) else MISMATCH


def lookup(page, want_ref, label='', type_=''):
    """The question with that id on the page, else (the page was drawn again and the ref is gone) the only one with
    the same label and type."""
    for q in page['questions']:
        if q['id'] == want_ref:
            return q
    same = [q for q in page['questions'] if label and norm(q.get('label')) == norm(label) and q.get('type', '') == type_]
    return same[0] if len(same) == 1 else None


def check(items, page):
    """[(planned answer, question or None, verdict)] for the answers to set."""
    out = []
    for p in items:
        q = lookup(page, p.ref, p.label, p.type)
        out.append((p, q, judge(p.value, q) if q else MISMATCH))
    return out


def clip(text, n=70):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + '...'


def is_group(q):
    """A question without a control of its own (radios, a checkbox group, a row of buttons): its options have the refs."""
    return q['id'].startswith('g:')


def target_refs(q, value):
    """What a mismatch is about: the question's ref, or for a group the refs of the wanted options."""
    if not is_group(q):
        return q['id']
    wanted = {norm(p) for p in picks_of(value)}
    return ','.join(o['ref'] for o in q.get('options') or [] if o.get('ref') and norm(o['text']) in wanted)


def quoted(value):
    """The wanted value for a report: JSON-quoted text, several picks joined with ' + '."""
    picks = picks_of(value)
    return ' + '.join(json.dumps(p, ensure_ascii=False) for p in picks) if len(picks) > 1 else json.dumps(str(value or ''), ensure_ascii=False)


# ---- the commands that set an answer ------------------------------------------------------------------------------------

def script_arg(name):
    """A script's path as the navigator's shell takes it (~/... when it is under the home folder)."""
    path, home = config.script(name).replace('\\', '/'), os.path.expanduser('~').replace('\\', '/')
    arg = '~' + path[len(home):] if path.startswith(home + '/') else path
    return arg if re.fullmatch(r'[\w./~-]+', arg) else shlex.quote(path)


def act(sub, ref, *args):
    """One cdp_act.py command line; every argument after the ref is shell-quoted, except the flags (--x)."""
    return ' '.join(['python3', script_arg('cdp_act.py'), sub, '--ref', shlex.quote(ref)]
                    + [a if a.startswith('--') and a.isascii() and ' ' not in a else shlex.quote(a) for a in args])


def chips_not_wanted(q, picks):
    """The picks a multi-pick list already shows that are not wanted (they are removed by hand, not by a command)."""
    shown = str(q.get('value') or '')
    if not shown.strip() or any(norm(p) == norm(shown) for p in picks):
        return []
    return [s.strip() for s in re.split(r'[,\n]', shown) if s.strip() and not any(same_answer(s, [p]) for p in picks)]


def commands(q, value):
    """([cdp_act.py commands], problem text or '', searched) that give question q the value. searched: some pick is
    not among the options listed, so the list is searched for it. A problem means no command can do it."""
    kind, opts, ref, picks = q.get('type', ''), q.get('options') or [], q['id'], picks_of(value)
    if kind == 'file':
        return [act('upload', ref, '--file', str(value))], '', False
    if is_group(q):  # radios, a checkbox group, a row of buttons: act on the options' own refs
        by_text = {norm(o['text']): o for o in opts if o.get('ref')}
        missing = [p for p in picks if norm(p) not in by_text]
        if missing:
            return [], 'no option reads %s; options: %s' % (quoted('\n'.join(missing)), clip(', '.join(o['text'] for o in opts), 150)), False
        wanted = [by_text[norm(p)] for p in picks]
        cmds = [act('click' if kind == 'buttons' else 'check', o['ref']) for o in wanted if o.get('selected') is not True]
        if kind == 'checkbox':  # a checkbox group keeps the boxes that are ticked: untick the ones not wanted
            keep = {norm(p) for p in picks}
            cmds += [act('check', o['ref'], '--off') for o in opts if o.get('ref') and o.get('selected') is True and norm(o['text']) not in keep]
        elif not picks:
            return [], 'cannot be cleared: a %s has no option that unsets it' % kind, False
        return cmds, '', False
    if kind == 'checkbox':  # one checkbox
        return [act('check', ref, *(() if norm(value) in YES else ('--off',)))], '', False
    if kind == 'select':  # a native select takes one pick at a time
        if not picks:
            return [], 'cannot be cleared: a select has no empty option to pick', False
        return [act('select', ref, '--value', p) for p in picks], '', False
    if kind in LISTED_TYPES:
        if not picks:
            if kind == 'combobox':  # a typed box: empty it
                return [act('type', ref, '--value', '', '--clear')], '', False
            return [], 'cannot be cleared: a dropdown has no empty option to pick', False
        if q.get('multiple') or len(picks) > 1:
            gone = chips_not_wanted(q, picks)
            if gone:
                return [], 'remove %s first' % ', '.join(gone), False
            picks = [p for p in picks if not same_answer(str(q.get('value') or ''), [p])]
        listed = {norm(o['text']) for o in opts}
        return [act('dropdown', ref, '--value', p) for p in picks], '', any(norm(p) not in listed for p in picks)
    return [act('type', ref, '--value', str(value or ''), '--clear')], '', False


# ---- the navigator's tools ---------------------------------------------------------------------------------------------

async def decide_answers(ctx: RunContext[FillDeps], graduation_date: str, resume_pdf: str, notes: str = '') -> str:
    """Read the form page that is open and have the answerer decide every answer from the profile, resume and saved
    posting. Returns a shell block that sets the fields (an `echo <label>` line, then the cdp_act.py commands, for each
    field), with a suggested timeout, then the counts of fields kept or skipped and numbered problems. It does not
    touch the page: you run the printed block yourself, exactly as printed, then call check_answers.
    graduation_date: the date chosen for this application (e.g. "May 2028"). resume_pdf: the path of the resume PDF to
    upload. notes: what the page shows or what went wrong (never what to answer; the answerer applies its own rules).
    Call it on each page that shows form fields, after simplify_autofill.py, and again if the page changed."""
    try:
        return await _decide(ctx, graduation_date, resume_pdf, notes)
    except Exception as e:
        return 'decide_answers FAILED: %s' % describe(e)


async def _decide(ctx, graduation_date, resume_pdf, notes):
    deps = ctx.deps
    page = await asyncio.to_thread(read_page, deps)
    if not page['questions']:
        return 'decide_answers: no form questions on this page (url %s). Look at the page with cdp_dom.py --refs.' % page.get('url', '')
    await asyncio.to_thread(add_dropdown_options, page, deps)
    plan = await run_answerer('answerer', await asyncio.to_thread(answerer_message, page, deps, graduation_date, resume_pdf, notes), ctx)
    by_id = {q['id']: q for q in page['questions']}
    for a in plan.answers:
        a.label = a.label or by_id.get(a.ref, {}).get('label', '')
    forced = force_documents(plan, page)
    if forced and deps.log:
        deps.log.event('note', text='decide_answers: set the file for %s (the answerer did not)' % ', '.join(map(repr, forced)))
    items = {a.ref: Planned(a.ref, a.label, by_id[a.ref].get('type', ''), a.action, a.value) for a in plan.answers if a.ref in by_id}
    deps.plan = Plan(page.get('url', ''), items)
    problems = ['[%s] %r - %s' % (p.kind, p.label, clip(p.detail, 150)) for p in plan.problems]
    problems += ['[answerer error] %r - the answer names a question that is not on the page (ref %s)' % (a.label, a.ref)
                 for a in plan.answers if a.action == 'set' and a.ref not in by_id]
    problems += ['[answerer error] %r - no answer given (ref %s)' % (q.get('label', ''), q['id'])
                 for q in page['questions'] if q.get('required') and q['id'] not in items]
    blocks, shown = [], 0   # blocks: one [echo label, command, ...] per field
    for p, q, verdict in check([p for p in items.values() if p.action == 'set'], page):
        if verdict == OK:
            shown += 1
            continue
        cmds, problem, searched = commands(q, p.value)
        if problem:
            problems.append('[other] %r - %s' % (p.label, problem))
        elif cmds:
            blocks.append(['echo ' + shlex.quote(clip(p.label or q.get('label', ''), 60) + (' (search)' if searched else ''))] + cmds)
    keep, skip = (sum(p.action == k for p in items.values()) for k in ('keep', 'skip'))
    out = ['decide_answers: %s' % ('%d fields to set' % len(blocks) if blocks else 'nothing to set')]
    if blocks:
        n = sum(len(b) - 1 for b in blocks)
        out += ['Run this block as printed in one shell call (timeout %d); it stops at the first command that fails:' % min(900, COMMAND_SECONDS * n),
                'set -e'] + [line for b in blocks for line in b]
    out.append('KEEP %d, SKIP %d, already shown %d' % (keep, skip, shown))
    if problems:
        out += ['problems:'] + ['%d. %s' % (i, p) for i, p in enumerate(problems, 1)]
    return '\n'.join(out)


def url_key(url):
    return str(url or '').split('#')[0]


async def check_answers(ctx: RunContext[FillDeps]) -> str:
    """Read the open form page again (no model, no changes) and compare it with the answers decide_answers gave for this
    page. Lists the fields that do not show their answer, required questions still empty, the page's own error
    messages and any CAPTCHA, or says "all answers shown". Call it after setting the fields of a page."""
    try:
        return await _check(ctx)
    except Exception as e:
        return 'check_answers FAILED: %s' % describe(e)


async def _check(ctx):
    deps = ctx.deps
    page = await asyncio.to_thread(read_page, deps, True)  # this read is the one saved for review
    plan, url = deps.plan, page.get('url', '')
    if plan is None:
        return 'check_answers: no answers were decided for this page (url %s). Call decide_answers first.' % url
    planned = list(plan.items.values())
    found = [p for p in planned if lookup(page, p.ref, p.label, p.type)]
    if url_key(plan.url) != url_key(url) or len(found) < max(1, len(planned) // 2):
        return ('check_answers: the page changed since decide_answers (%d of %d decided fields are gone, url %s): '
                'call decide_answers for this page.' % (len(planned) - len(found), len(planned), url))
    res = check([p for p in planned if p.action == 'set'], page)
    bad = ['%d. %r [%s]: wanted %s, page shows %s' % (
        i, clip(p.label or (q or {}).get('label', p.ref), 50), target_refs(q, p.value) if q else p.ref, clip(quoted(p.value), 80),
        repr(clip(shown_value(q), 80)) if q else 'nothing (the field is not on the page now)')
        for i, (p, q) in enumerate([(p, q) for p, q, v in res if v == MISMATCH], 1)]
    unsure = [clip(p.label or q.get('label', p.ref), 40) for p, q, v in res if v == UNVERIFIED]
    known = {p.ref for p in planned} | {q['id'] for p in found for q in [lookup(page, p.ref, p.label, p.type)]}
    empty = [q for q in page['questions'] if q.get('required') and not q.get('filled')]
    out = []
    if bad:
        out += ['%d answers not shown:' % len(bad)] + bad
    for label, qs in (('required but still empty', [q for q in empty if q['id'] in known]),
                      ('required, not decided yet (call decide_answers again)', [q for q in empty if q['id'] not in known])):
        if qs:
            out.append('%s: %s' % (label, ', '.join('%r [%s]' % (clip(q.get('label', ''), 40), q['id']) for q in qs[:8])))
    if page.get('errors'):
        out.append('page messages: ' + clip(' | '.join(map(str, page['errors'])), 300))
    captchas = [c for c in page.get('captcha') or [] if str(c.get('state', '')).lower() in ('shown', 'unknown')]
    if captchas:
        out.append('captcha: ' + clip(json.dumps(captchas, ensure_ascii=False), 200))
    out = out or ['check_answers: all answers shown']
    if unsure:
        out.append('cannot verify (the page shows no value for them; use a screenshot, do not retry): ' + ', '.join(map(repr, unsure[:6])))
    for q in [q for q in page['questions'] if q.get('type') == 'file'][:3]:
        out.append('file slot %r: %s' % (q.get('label', ''), ('shows ' + clip(shown_value(q))) if shown_value(q) else 'empty'))
    return '\n'.join(out)
