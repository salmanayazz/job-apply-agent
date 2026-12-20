#!/usr/bin/env python3
"""Form pages in code: reading the questions, the decider's message, setting answers, and checking what the page shows.

  read_page(L)              the page's questions from cdp_dom --json --answers, each with an id (see below)
  add_dropdown_options      the options of dropdowns that list none, read by opening each one
  decider_message(...)      what the decider is given: the questions, profile, resume, posting, earlier answers, rulings
  commands(q, value)        the cdp_act commands (argv lists) that give a question a value, or why none can
  apply(L, items, page)     run them for every answer the page does not show yet; a failure skips only that field
  check(items, page)        compare each answer with what the page shows: ok, mismatch or unverified
  Brief                     the filler's brief: the questions it may act on and their values

Question ids: a question with its own control is named by that control's ref. A group (radios, a checkbox group, a row of
buttons) has no control of its own: it is named `g:` plus its first option's ref, and its options carry their refs.
A question only the screenshot shows (the scout adds it) is named `v1`, `v2`, ... and is set by the filler.
"""
import dataclasses
import json
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import tools  # noqa: E402
from answers import norm, same_answer  # noqa: E402  (the same matching cdp_act.py uses)

MAX_LISTED = 12         # dropdowns whose options are read
MAX_OPTIONS = 60        # options kept per dropdown
MAX_POSTING = 12000     # characters of the posting given to the decider
LISTED_TYPES = ('dropdown', 'combobox')   # picked from a list that opens (a native select lists its own options)
CHOICE_TYPES = ('radio', 'checkbox', 'buttons', 'select')  # the options show which are selected
YES = ('yes', 'true', 'checked', 'check', 'on', '1')
OFF = ('no', 'false', 'unchecked', 'uncheck', 'off', '0')
HIDDEN_VALUE = '[not recorded]'   # a value the inspector never reads (password, code, ID number)
OK, MISMATCH, UNVERIFIED = 'ok', 'mismatch', 'unverified'
REF_LINE = re.compile(r'^\s+((?:f\d+:)?e\d+) \| (.*)$')
COUNT_LINE = re.compile(r'^options \((\d+)\)')


@dataclasses.dataclass
class Planned:
    """One decided answer, with what is needed to find its question again."""
    id: str
    label: str
    type: str
    action: str        # set, keep or skip
    value: str = ''
    why: str = ''
    sure: bool = True


@dataclasses.dataclass
class PageState:
    """The form page being filled: its questions and the answers decided for it."""
    n: int                     # form page number in this listing
    url: str
    key: str                   # which page this is (applicant.page_key)
    questions: list            # prepared questions (with required as the scout judged it)
    items: dict = dataclasses.field(default_factory=dict)    # id -> Planned
    problems: list = dataclasses.field(default_factory=list)  # [kind, label, detail]
    notes: str = ''            # the scout's notes
    last_page: str = ''        # the scout's guess: yes, no, unknown
    report: dict = dataclasses.field(default_factory=dict)    # the last check (see check_report)


@dataclasses.dataclass
class BriefItem:
    id: str
    label: str
    type: str
    value: str
    where: str = ''    # a question only the screenshot shows: where it is

    def picks(self):
        return picks_of(self.value) or [self.value]

    def allows(self, text):
        """True for the value itself, one of its picks, or the start of one (a few letters typed to search a list)."""
        t = norm(text)
        return bool(t) and any(norm(p) == t or (len(t) >= 2 and norm(p).startswith(t)) for p in self.picks() + [self.value])


@dataclasses.dataclass
class Brief:
    items: dict                # id -> BriefItem
    options: dict = dataclasses.field(default_factory=dict)  # id -> {option ref: text} from list_options


# ---- reading the page -----------------------------------------------------------------------------------------------------

def json_line(text):
    """The last line of text that is a JSON object, as a dict, else None."""
    for line in reversed((text or '').splitlines()):
        if line.startswith('{'):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def read_page(L, save=False):
    """The page as a dict from cdp_dom --json --answers (a snapshot is saved for review only when save is set).
    Raises RuntimeError with what went wrong."""
    code, text = tools.browse(L, 'cdp_dom', '--json', '--answers', *([] if save else ['--no-save']), timeout=120)
    page = json_line(text)
    if page is None:
        raise RuntimeError('the page could not be read (exit %s): %s' % (code, (text or '').strip()[-300:]))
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


def parse_options(text):
    """([{ref, text}], total count, list left open) from `cdp_act dropdown --list --json`; the printed text form
    (an `options (N):` line, then `  <ref> | <text>` lines) is read too."""
    d = json_line(text)
    if d is not None and 'options' in d:
        return [{'ref': o['ref'], 'text': o['text']} for o in d['options']][:MAX_OPTIONS], int(d.get('n') or 0), bool(d.get('left_open'))
    opts, n = [], 0
    for line in (text or '').splitlines():
        m = REF_LINE.match(line)
        if m and not any(o['ref'] == m.group(1) for o in opts):
            opts.append({'ref': m.group(1), 'text': m.group(2).strip()})
        c = COUNT_LINE.match(line)
        n = int(c.group(1)) if c else n
    return opts[:MAX_OPTIONS], max(n, len(opts)), 'the list is left open' in (text or '')


def add_dropdown_options(page, L):
    """Fill in `options` of dropdown and combobox questions that list none, by opening each one. A native select lists
    its own. Only the texts are kept: an option's ref is gone once the list is closed again."""
    todo = [q for q in page['questions'] if q.get('type') in LISTED_TYPES and not q.get('options')]
    for q in todo[:MAX_LISTED]:
        code, text = tools.browse(L, 'cdp_act', 'dropdown', '--ref', q['ref'], '--list', '--json')
        opts, n, left_open = parse_options(text)
        if left_open:  # close the list again; Escape would also close the popup the field sits in
            tools.browse(L, 'cdp_act', *(('click', '--ref', q['ref']) if q.get('popup') else ('key', 'Escape')), timeout=30)
        if code != 0 and not opts:
            continue
        q['options'] = [{'text': o['text']} for o in opts]
        q['options_note'] = ('%d options, first %d shown; the rest are found by typing a few letters' % (n, len(opts))
                             if n > len(opts) else 'no options listed; a search box: type a few letters to find one' if not opts else '')


def values(page):
    """{id: shown value} of every question, to tell what changed between two readings."""
    return {q['id']: shown_value(q) for q in page['questions']}


# ---- what the decider is given --------------------------------------------------------------------------------------------

def read_file(path, limit=60000):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read(limit)
    except OSError:
        return ''


def posting_text(L=None, limit=MAX_POSTING):
    """The posting saved for the current attempt (save_posting), else what the listing URL shows over curl, else ''."""
    try:
        import attempt
        aid = attempt.current_id()
        text = read_file(os.path.join(attempt.folder(aid), 'posting.txt'), limit) if aid else ''
    except Exception:
        text = ''
    if not text and L is not None and L.row.get('url'):
        try:
            import resume_tailor
            text = (resume_tailor.posting_text(L.row['url']) or '')[:limit]
        except Exception:
            text = ''
    return '' if text.strip().upper().startswith('NONE') else text


def resume_text():
    try:
        import portfolio
        return portfolio.resume_text() or ''
    except Exception:
        return ''


def profile_text():
    try:
        import portfolio
        return read_file(portfolio.PROFILE)
    except Exception:
        return ''


def compact_question(q):
    """The fields of a question the decider needs (empty ones left out). Options of a group carry their refs."""
    out = {'id': q['id']}
    if q.get('type') == 'date':
        out['format'] = 'YYYY-MM-DD'  # what a native date input takes
    out.update({k: q[k] for k in ('label', 'type', 'required', 'filled', 'invalid', 'multiple', 'value', 'options_note', 'where')
                if q.get(k) not in (None, '', [], False)})
    if q.get('options'):
        out['options'] = [dict({k: o[k] for k in ('ref', 'text') if o.get(k)},
                               **({'selected': True} if o.get('selected') else {'selected': 'unknown'} if o.get('selected', False) is None else {}))
                          for o in q['options']]
    return out


def data_block(name, text):
    """Untrusted text (page, posting) between markers, so it reads as data."""
    return '<<%s>>\n%s\n<<END %s>>' % (name, text, name)


def decider_message(L, page, questions, notes='', rulings=()):
    import portfolio
    row = L.row
    parts = ['Country: %s' % row.get('country', ''), 'Company: %s' % row.get('company', ''), 'Role: %s' % row.get('title', ''),
             'Graduation date for this application: %s' % L.graduation, 'Resume PDF to upload: %s' % L.resume_pdf,
             'Form page %d: %s (%s)' % (L.pages, page.get('title', ''), page.get('url', ''))]
    parts += ['', 'FILES ON HAND (paths only):', '- resume: %s' % L.resume_pdf]
    parts += ['- %s: %s' % kv for kv in portfolio.documents().items()]
    if rulings:
        parts += ['', 'RULINGS BY THE APPLICANT (final; apply them as given):'] + ['- %s' % r for r in rulings]
    if notes:
        parts += ['', 'Notes on the page: %s' % notes]
    if L.answered:
        parts += ['', 'ANSWERS GIVEN ON EARLIER PAGES (stay consistent with them):',
                  json.dumps(L.answered[-60:], ensure_ascii=False)]
    parts += ['', 'QUESTIONS (JSON):', data_block('QUESTIONS', json.dumps([compact_question(q) for q in questions], ensure_ascii=False))]
    if page.get('errors'):
        parts += ['', data_block('PAGE MESSAGES', ' | '.join(map(str, page['errors'])))]
    parts += ['', 'APPLICANT PROFILE:', profile_text() or '(missing)', '', 'RESUME (plain text):', resume_text() or '(missing)']
    parts += ['', data_block('JOB POSTING', posting_text(L) or '(not saved)')]
    return '\n'.join(parts)


def force_documents(items, page, problems):
    """A required file question that names a document on hand is set to that file, whatever the decider said.
    Changes items and problems in place; returns the labels it changed."""
    import portfolio
    have, changed = portfolio.documents(), []
    for q in page['questions']:
        name = portfolio.document_for(q.get('label')) if q.get('type') == 'file' and q.get('required') else ''
        if name not in have:
            continue
        p = items.get(q['id'])
        if p and p.action == 'set' and p.value == have[name]:
            continue
        items[q['id']] = Planned(q['id'], q.get('label', ''), 'file', 'set', have[name], 'rule: required %s slot' % name, True)
        problems[:] = [x for x in problems if norm(x[1]) != norm(q.get('label'))]
        changed.append(q.get('label', ''))
    return changed


# ---- comparing what was decided with what the page shows ------------------------------------------------------------------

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


def lookup(page, want_id, label='', type_=''):
    """The question with that id on the page, else (the page was drawn again and the ref is gone) the only one with
    the same label and type."""
    for q in page['questions']:
        if q['id'] == want_id:
            return q
    same = [q for q in page['questions'] if label and norm(q.get('label')) == norm(label) and q.get('type', '') == type_]
    return same[0] if len(same) == 1 else None


def check(items, page):
    """[(planned answer, question or None, verdict)] for the answers to set. A question only the screenshot shows is
    UNVERIFIED (the filler reports it)."""
    out = []
    for p in items:
        if p.id.startswith('v'):
            out.append((p, None, UNVERIFIED))
            continue
        q = lookup(page, p.id, p.label, p.type)
        out.append((p, q, judge(p.value, q) if q else MISMATCH))
    return out


def clip(text, n=70):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + '...'


def is_group(q_or_id):
    """A question without a control of its own (radios, a checkbox group, a row of buttons): its options have the refs."""
    return (q_or_id if isinstance(q_or_id, str) else q_or_id['id']).startswith('g:')


def control_ref(qid):
    """The ref a command acts on for a question id (a group: its first option)."""
    return qid[2:] if qid.startswith('g:') else qid


def quoted(value):
    """The wanted value for a report: JSON-quoted text, several picks joined with ' + '."""
    picks = picks_of(value)
    return ' + '.join(json.dumps(p, ensure_ascii=False) for p in picks) if len(picks) > 1 else json.dumps(str(value or ''), ensure_ascii=False)


# ---- the commands that set an answer --------------------------------------------------------------------------------------

def chips_not_wanted(q, picks):
    """The picks a multi-pick list already shows that are not wanted (they are removed by hand, not by a command)."""
    shown = str(q.get('value') or '')
    if not shown.strip() or any(norm(p) == norm(shown) for p in picks):
        return []
    return [s.strip() for s in re.split(r'[,\n]', shown) if s.strip() and not any(same_answer(s, [p]) for p in picks)]


def commands(q, value):
    """([cdp_act argv], problem text or '', searched) that give question q the value. searched: some pick is not among
    the options listed, so the list is searched for it. A problem means no command can do it."""
    kind, opts, ref, picks = q.get('type', ''), q.get('options') or [], q['id'], picks_of(value)
    if kind == 'file':
        return [['upload', '--ref', ref, '--file', str(value)]], '', False
    if is_group(q):  # radios, a checkbox group, a row of buttons: act on the options' own refs
        by_text = {norm(o['text']): o for o in opts if o.get('ref')}
        missing = [p for p in picks if norm(p) not in by_text]
        if missing:
            return [], 'no option reads %s; options: %s' % (quoted('\n'.join(missing)), clip(', '.join(o['text'] for o in opts), 150)), False
        wanted = [by_text[norm(p)] for p in picks]
        cmds = [['click' if kind == 'buttons' else 'check', '--ref', o['ref']] for o in wanted if o.get('selected') is not True]
        if kind == 'checkbox':  # a checkbox group keeps the boxes that are ticked: untick the ones not wanted
            keep = {norm(p) for p in picks}
            cmds += [['check', '--ref', o['ref'], '--off'] for o in opts if o.get('ref') and o.get('selected') is True and norm(o['text']) not in keep]
        elif not picks:
            return [], 'cannot be cleared: a %s has no option that unsets it' % kind, False
        return cmds, '', False
    if kind == 'checkbox':  # one checkbox
        return [['check', '--ref', ref] + ([] if norm(value) in YES else ['--off'])], '', False
    if kind == 'select':  # a native select takes one pick at a time
        if not picks:
            return [], 'cannot be cleared: a select has no empty option to pick', False
        return [['select', '--ref', ref, '--value', p] for p in picks], '', False
    if kind in LISTED_TYPES:
        if not picks:
            if kind == 'combobox':  # a typed box: empty it
                return [['type', '--ref', ref, '--value', '', '--clear']], '', False
            return [], 'cannot be cleared: a dropdown has no empty option to pick', False
        if q.get('multiple') or len(picks) > 1:
            gone = chips_not_wanted(q, picks)
            if gone:
                return [], 'remove %s first' % ', '.join(gone), False
            picks = [p for p in picks if not same_answer(str(q.get('value') or ''), [p])]
        listed = {norm(o['text']) for o in opts}
        return [['dropdown', '--ref', ref, '--value', p] for p in picks], '', any(norm(p) not in listed for p in picks)
    return [['type', '--ref', ref, '--value', str(value or ''), '--clear']], '', False


def apply_one(L, q, value):
    """Run the commands that give q the value; the lines to report (the command's last lines, or the problem)."""
    import guard
    why = guard.value_problem(value, profile_text())
    if why:
        return [why]
    cmds, problem, searched = commands(q, value)
    if problem:
        return ['not set: ' + problem]
    lines = []
    for argv in cmds:
        code, text = tools.browse(L, 'cdp_act', *argv, timeout=60)
        tail = [l for l in text.strip().splitlines() if l.strip()][-3:]
        lines.append('%s %s: %s' % (argv[0], 'ok' if code == 0 else 'FAILED (exit %s)' % code, ' | '.join(tail)))
        if code != 0:
            break
    return lines or ['nothing to do']


def apply(L, items, page):
    """Set every answer the page does not show yet, field by field; a failure skips only that field.
    Returns {id: lines} of the fields it acted on."""
    done = {}
    for p, q, verdict in check([p for p in items if p.action == 'set' and not p.id.startswith('v')], page):
        if verdict == OK or q is None:
            continue
        done[p.id] = apply_one(L, q, p.value)
    return done


# ---- the check after setting --------------------------------------------------------------------------------------------

def check_report(state, page):
    """What the page shows against the answers decided for it: {mismatch: [(Planned, shown)], unverified: [Planned],
    empty: [question], undecided: [question], messages, captcha, files: [(label, shown)], gone: bool}."""
    planned = list(state.items.values())
    found = [p for p in planned if p.id.startswith('v') or lookup(page, p.id, p.label, p.type)]
    gone = bool(planned) and len(found) < max(1, len(planned) // 2)
    res = check([p for p in planned if p.action == 'set' and p.sure], page)  # an unsure answer is not set until ruled on
    known = {p.id for p in planned}
    held = {p.id for p in planned if p.action == 'set' and not p.sure}
    empty = [q for q in page['questions'] if q.get('required') and not q.get('filled') and q['id'] not in held]
    return {
        'gone': gone or url_key(state.url) != url_key(page.get('url')),
        'mismatch': [(p, shown_value(q) if q else None) for p, q, v in res if v == MISMATCH],
        'unverified': [p for p, q, v in res if v == UNVERIFIED],
        'empty': [q for q in empty if q['id'] in known],
        'undecided': [q for q in empty if q['id'] not in known],
        'messages': [str(m) for m in page.get('errors') or []],
        'captcha': [c for c in page.get('captcha') or [] if str(c.get('state', '')).lower() in ('shown', 'unknown')],
        'files': [(q.get('label', ''), shown_value(q)) for q in page['questions'] if q.get('type') == 'file'][:3],
    }


def url_key(url):
    return str(url or '').split('#')[0]
