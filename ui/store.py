"""Core of the review UI: rounds (one per run log) and the attempts in them. Standard library only.

Everything (CLI, HTTP API, web page) goes through this module. The attempts themselves are written by the run
(scripts/tracking/attempt.py: one folder per attempt in ~/run_logs/applications/); this module only reads them, plus the
review fields (verdict, notes, audited), manual posting captures and fetches, reapply requests (scripts/tracking/reapply.py),
and listings the owner applied to by hand (scripts/tracking/manual.py).
"""
import email
import email.policy
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import base64

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'scripts'))
import config  # noqa: E402,F401  (the scripts/ subfolders on sys.path, .env read)
import attempt  # noqa: E402
import agent_log  # noqa: E402  (what each agent is doing, from its run log)
import answers  # noqa: E402
import reapply  # noqa: E402
import manual  # noqa: E402
import sources  # noqa: E402
import llm  # noqa: E402  (model listing; pydantic-ai is only imported when a model is built)
import llm_settings  # noqa: E402  (which LLM each role uses, the pipeline settings)
import pipeline  # noqa: E402  (the queue database)
import questions  # noqa: E402  (questions the applicant asked the owner)

VERDICTS = ('unreviewed', 'success', 'failure')
AUDITORS = ('owner', 'claude')
GROUPS = ('APPLIED', 'MANUAL', 'FAILED', 'UNCONFIRMED', 'BLOCKED', 'INELIGIBLE', 'SKIPPED', 'IN PROGRESS', 'OTHER')
ID_RX = attempt.ID_RX
html_to_text = attempt.html_to_text
_imported = [0.0]
_lock = threading.Lock()


class Err(Exception):
    pass


def _dir(aid):
    if not ID_RX.match(aid or ''):
        raise Err('bad id: %r' % (aid,))
    return attempt.folder(aid)


def refresh(force=False):
    """Bring older run log lines in as attempts (at most once a minute unless forced). Returns the number created."""
    with _lock:
        if not force and time.time() - _imported[0] < 60:
            return 0
        _imported[0] = time.time()
        return attempt.import_history()


def group(m):
    if m.get('manual'):
        return 'MANUAL'  # applied by hand by the owner (manual.py): APPLIED in the records, not the bot's success
    s = (m.get('status') or '').upper()
    if s in ('BLOCKED', 'INELIGIBLE') and (m.get('reason') or '').lower().startswith('prescreen'):
        return 'SKIPPED'
    return s if s in GROUPS else 'OTHER'  # older run logs: NOT_ATTEMPTED, INCOMPLETE and the like


def _files(m):
    d = attempt.folder(m['id'])
    return {'has_posting': os.path.exists(os.path.join(d, 'posting.html')),
            'has_resume': os.path.exists(os.path.join(d, 'resume.pdf')),
            'has_text': os.path.exists(os.path.join(d, 'posting.txt'))}


SUMMARY = ('id', 'run', 'company', 'role', 'location', 'country', 'status', 'reason', 'started', 'finished', 'minutes',
           'verdict', 'url_key', 'audited', 'audited_by', 'manual')


def is_retried(m):
    """True for either attempt of a retry pair (the first try, and the retry that followed it)."""
    return bool(m.get('previous_attempt') or m.get('next_attempt'))


def _summary(m, pend):
    s = {k: m.get(k) for k in SUMMARY}
    s['group'] = group(m)
    s['audited'] = bool(m.get('audited'))
    s['manual'] = bool(m.get('manual'))
    s['retried'] = is_retried(m)
    s['on_retry'] = m.get('try') == 2
    s['reapply'] = 'pending' if m.get('url_key') in pend else None
    s.update(_files(m))
    return s


def _all():
    refresh()
    return attempt.all_meta()


def _when(m):
    return m.get('finished') or m.get('started') or ''


def attempts(run=None, q=None, status=None, audited=None, retried=None):
    """audited: None = all, True = only audited, False = only not audited. retried: the same, for retry pairs."""
    pend = reapply.pending()
    words = (q or '').lower().split()
    out = []
    for m in _all():
        if run and m.get('run') != run:
            continue
        if status and group(m) != status.upper():
            continue
        if audited is not None and bool(m.get('audited')) != audited:
            continue
        if retried is not None and is_retried(m) != retried:
            continue
        hay = ' '.join(str(m.get(k) or '') for k in ('company', 'role', 'location')).lower()
        if any(w not in hay for w in words):
            continue
        out.append(_summary(m, pend))
    out.sort(key=_when, reverse=True)
    return out


def rounds():
    by = {}
    for a in attempts():
        r = by.setdefault(a['run'] or '', {'run': a['run'] or '', 'started': attempt.run_start(a['run'] or '') or None,
                                           'total': 0, 'audited': 0, 'counts': {g: 0 for g in GROUPS}})
        r['total'] += 1
        r['audited'] += a['audited']
        r['counts'][a['group']] += 1
    # the 'manual' round (applied by hand) sorts by its newest entry
    for r in by.values():
        if r['run'] == 'manual':
            r['started'] = max((_when(a) for a in attempts(run='manual')), default=None)
    out = sorted(by.values(), key=lambda r: r['started'] or '', reverse=True)
    return out


def totals():
    c = {g: 0 for g in GROUPS}
    for a in attempts():
        c[a['group']] += 1
    tried = c['APPLIED'] + c['FAILED'] + c['UNCONFIRMED'] + c['BLOCKED'] + c['INELIGIBLE']  # the bot's tries: MANUAL is not one
    every = attempts()
    return {'counts': c, 'total': sum(c.values()), 'rounds': len(rounds()), 'audited': sum(a['audited'] for a in every),
            'success_rate': round(100.0 * c['APPLIED'] / tried, 1) if tried else None}


def _answers(path):
    if not path or not os.path.exists(path):
        return None
    pages, actions, outcome = [], [], None
    for r in answers.read(path):
        k = r.get('kind')
        if k == 'snapshot':
            pages.append({'ts': r.get('ts'), 'title': r.get('title', ''), 'url': r.get('url', ''), 'host': r.get('host', ''),
                          'fields': [{'label': f.get('label', ''), 'value': f.get('value'), 'required': bool(f.get('required'))}
                                     for f in r.get('fields', [])]})
        elif k == 'set':
            actions.append({key: r.get(key) for key in ('ts', 'cmd', 'label', 'question', 'value', 'shown', 'host', 'ok')})
        elif k == 'outcome':
            outcome = {key: r.get(key) for key in ('ts', 'status', 'reason')}
    return {'pages': pages, 'actions': actions, 'outcome': outcome}


def _load(aid):
    m = attempt.load(aid) if ID_RX.match(aid or '') else None
    if m is None:
        raise Err('no such attempt: %s' % aid)
    return m


def _tries(m):
    """Both tries of a retry pair, first try first ([] for an attempt that is not part of one)."""
    first = (attempt.load(m['previous_attempt']) if m.get('previous_attempt') else None) or m
    second = (attempt.load(first['next_attempt']) if first.get('next_attempt') else None) or (m if first is not m else None)
    if second is None:
        return []
    return [{'try': i + 1, 'id': t['id'], 'model': t.get('model') or '', 'status': t.get('status'), 'group': group(t),
             'reason': t.get('reason') or '', 'agent_logs': t.get('agent_logs') or [], 'current': t['id'] == m['id']}
            for i, t in enumerate((first, second))]


def get(aid, text=True):
    m = _load(aid)
    m.update(_files(m))
    m['group'] = group(m)
    m['audited'] = bool(m.get('audited'))  # attempts written before the audited check have none of these
    for k in ('audited_by', 'audited_at'):
        m.setdefault(k, None)
    m.setdefault('audit_note', '')
    m['manual'] = bool(m.get('manual'))
    pend = reapply.pending()
    m['reapply'] = pend.get(m.get('url_key')) if m.get('url_key') else None
    m['other_attempts'] = [{k: o.get(k) for k in ('id', 'run', 'status', 'started')} | {'group': group(o)}
                           for o in sorted(attempt.all_meta(), key=_when)
                           if o['id'] != aid and o.get('url_key') and o.get('url_key') == m.get('url_key')]
    m['on_retry'] = m.get('try') == 2
    m['tries'] = _tries(m)
    if text:
        p = os.path.join(_dir(aid), 'posting.txt')
        m['posting_text'] = open(p, encoding='utf-8', errors='replace').read() if os.path.exists(p) else None
        m['answers'] = _answers(m.get('answers_file'))
    return m


def set_review(aid, verdict=None, notes=None):
    _load(aid)
    f = {'review_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    if verdict is not None:
        if verdict not in VERDICTS:
            raise Err('verdict must be one of %s' % ', '.join(VERDICTS))
        f['verdict'] = verdict
    if notes is not None:
        f['notes'] = str(notes)[:20000]
    attempt.update(aid, **f)
    return get(aid, text=False)


def set_audit(aid, audited=True, by='owner', note=None):
    """The audited check: someone (the owner or Claude) looked at this attempt's results and they were right, or the
    problem they showed has been dealt with. Clearing it removes who and when."""
    _load(aid)
    if audited:
        if by not in AUDITORS:
            raise Err('audited by must be one of %s' % ', '.join(AUDITORS))
        f = {'audited': True, 'audited_by': by, 'audited_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        if note is not None:
            f['audit_note'] = str(note)[:5000]
    else:
        f = {'audited': False, 'audited_by': None, 'audited_at': None}
        if note is not None:
            f['audit_note'] = str(note)[:5000]
    attempt.update(aid, **f)
    return get(aid, text=False)


def mark_manual(aid=None, url='', company='', role='', location='', note=''):
    """The owner applied by hand: record it so no run applies again, with the job details (scripts/tracking/manual.py).
    With aid, the listing of that attempt. Returns the new attempt."""
    if aid:
        _load(aid)
    elif not (url or '').strip():
        raise Err('give the URL of the job you applied to')
    try:
        m = manual.add(url, company, role, location, note, aid or '')
    except (manual.Err, SystemExit) as e:
        raise Err(str(e))
    return get(m['id'], text=False)


def lookup(url):
    """Job details found at URL, for the applied-by-hand form (nothing is recorded)."""
    try:
        d = manual.fetch_details(url)
    except manual.Err as e:
        raise Err(str(e))
    return {k: d.get(k) for k in ('company', 'role', 'location', 'posting_url', 'source', 'title', 'facts')} | {
        'text_chars': len(d['text'])}


def fetch_posting(aid, url=None):
    """Fetch the posting over HTTP (no browser, so safe during a run) and save it on the attempt."""
    m = _load(aid)
    target = url or m.get('posting_url') or m.get('listing_url') or m.get('apply_url')
    if not target:
        raise Err('this attempt has no URL to fetch; give one')
    try:
        d = manual.fetch_details(target)
    except manual.Err as e:
        raise Err(str(e))
    attempt.store_posting(aid, d['html'], d['posting_url'])
    attempt.update(aid, details=d.get('facts') or m.get('details') or {}, details_source=d.get('source') or '')
    return get(aid, text=False)


def download_name(aid, ext):
    m = _load(aid)
    base = re.sub(r'[^A-Za-z0-9 ._-]+', '', '%s - %s' % (m.get('company') or 'job', m.get('role') or aid)).strip()[:120]
    return (base or aid) + ext


def request_reapply(aid, note=''):
    m = _load(aid)
    if not (m.get('url_key') or '').startswith('http'):
        raise Err('this attempt has no listing URL, so it cannot be queued again')
    if not m.get('role_key'):
        raise Err('this attempt has no role key (company|title|location), so it cannot be queued again')
    try:
        reapply.add(m['url_key'], m['role_key'], m.get('company') or '', m.get('role') or '', m.get('location') or '',
                    m.get('country') or '', m.get('listing_url') or m['url_key'], note, aid)
    except (ValueError, SystemExit) as e:
        raise Err(str(e))
    return get(aid, text=False)


def cancel_reapply(aid):
    m = _load(aid)
    try:
        reapply.cancel(m.get('url_key') or '')
    except SystemExit as e:
        raise Err(str(e))
    return get(aid, text=False)


def attach_resume(aid, path):
    _load(aid)
    src = os.path.expanduser(path or '')
    if not os.path.isfile(src):
        raise Err('resume file not found: %s' % src)
    shutil.copyfile(src, os.path.join(_dir(aid), 'resume.pdf'))
    attempt.update(aid, resume_from='attached after the run: %s' % os.path.basename(src))
    return get(aid, text=False)


# ---- manual posting capture (for attempts the run did not save one for) ----------------------------------------------

_URL_ATTR = re.compile(r'''(?is)(\b(?:src|href|poster|data-src)\s*=\s*)(["'])(.*?)\2''')
_CSS_URL = re.compile(r'''url\(\s*(["']?)(.*?)\1\s*\)''', re.I)
_SCRIPT = re.compile(r'(?is)<script\b.*?</script\s*>|<script\b[^>]*/>')


def mhtml_to_html(mhtml_bytes):
    """Turn an MHTML capture into one self-contained HTML string (data: URIs, no scripts)."""
    msg = email.message_from_bytes(mhtml_bytes, policy=email.policy.default)
    parts = list(msg.walk()) if msg.is_multipart() else [msg]
    res = {}
    main = None
    for p in parts:
        if p.is_multipart():
            continue
        loc = p.get('Content-Location')
        ctype = p.get_content_type()
        data = p.get_payload(decode=True) or b''
        if main is None and ctype == 'text/html':
            main = (loc, p, data)
            continue
        if loc:
            res[loc] = (ctype, data, p)
    if main is None:
        raise Err('no text/html part in snapshot')

    def data_uri(ctype, data):
        return 'data:%s;base64,%s' % (ctype, base64.b64encode(data).decode())

    def fix_css(css, depth=0):
        def sub(m):
            u = m.group(2)
            if u.startswith('data:') or u.startswith('#') or not u:
                return m.group(0)
            r = res.get(html.unescape(u))
            if not r:
                return m.group(0)
            ctype, data, _ = r
            if ctype == 'text/css' and depth < 3:
                data = fix_css(data.decode('utf-8', 'replace'), depth + 1).encode()
            return 'url("%s")' % data_uri(ctype, data)
        return _CSS_URL.sub(sub, css)

    loc, part, data = main
    charset = part.get_content_charset() or 'utf-8'
    page = data.decode(charset, 'replace')
    page = _SCRIPT.sub('', page)
    page = re.sub(r'(?i)<meta[^>]+http-equiv=["\']?(content-security-policy|refresh)[^>]*>', '', page)

    def link(m):
        tag = m.group(0)
        if not re.search(r'(?i)rel=["\']?stylesheet', tag):
            return tag
        h = re.search(r'(?i)href=["\']([^"\']+)["\']', tag)
        r = res.get(html.unescape(h.group(1))) if h else None
        if not r:
            return tag
        return '<style>%s</style>' % fix_css(r[1].decode('utf-8', 'replace'))
    page = re.sub(r'(?is)<link\b[^>]*>', link, page)
    page = re.sub(r'(?is)(<style\b[^>]*>)(.*?)(</style>)',
                  lambda m: m.group(1) + fix_css(m.group(2)) + m.group(3), page)
    page = re.sub(r'''(?is)(style\s*=\s*")([^"]*)(")''',
                  lambda m: m.group(1) + fix_css(m.group(2)) + m.group(3), page)

    def attr(m):
        u = html.unescape(m.group(3))
        r = res.get(u)
        if r and not r[0].startswith('text/html'):
            return '%s%s%s%s' % (m.group(1), m.group(2), data_uri(r[0], r[1]), m.group(2))
        return m.group(0)
    page = _URL_ATTR.sub(attr, page)
    page = re.sub(r'(?i)\bsrcset\s*=\s*"[^"]*"', '', page)
    base = '<base target="_blank">'
    if re.search(r'(?i)<head[^>]*>', page):
        page = re.sub(r'(?i)(<head[^>]*>)', r'\1' + base, page, count=1)
    else:
        page = base + page
    return page


def snapshot(aid, html_file=None, tab=None, navigate=True, url=None):
    """Save the job posting of attempt `aid` from an HTML/MHTML file, or from the agent browser (scripts/browser_interaction/page_capture.py)."""
    m = _load(aid)
    if html_file:
        with open(os.path.expanduser(html_file), 'rb') as f:
            raw = f.read()
        if raw.lstrip()[:5].lower() == b'from:' or b'MIME-Version' in raw[:2000]:
            page = mhtml_to_html(raw)
        else:
            page = raw.decode('utf-8', 'replace')
        attempt.store_posting(aid, page, url or attempt.page_url(page) or m.get('posting_url'))
        return get(aid, text=False)
    import browser
    target = url or m.get('posting_url') or m.get('apply_url') or m.get('listing_url')
    fd, out = tempfile.mkstemp(suffix='.html')
    os.close(fd)
    try:
        argv = ['--out', out, '--tab', str(tab if tab is not None else 0)] + (['--url', target] if navigate and target else [])
        code, msg = browser.dispatch('page_capture', argv)  # runs in the browser daemon (scripts/browser_interaction/page_capture.py)
        if code != 0:
            raise Err('capture from the agent browser failed: %s' % msg.strip()[-300:])
        with open(out, encoding='utf-8') as f:
            page = f.read()
        attempt.store_posting(aid, page)
        return get(aid, text=False)
    finally:
        os.unlink(out)


def job_sources():
    """Every job source with its on/off switch (scripts/job_sources/sources.py)."""
    return sources.all_sources()


def set_job_source(sid, on):
    try:
        return sources.set_enabled(sid, on)
    except sources.Err as e:
        raise Err(str(e))


# ---- the pipeline: LLM settings, queue, questions (scripts/agent/) ----------------------------------------------------

def settings():
    """The LLM role settings and pipeline settings, with each source's poll interval. API keys are never included."""
    d = llm_settings.as_json()
    d['sources'] = [dict(x, poll_minutes=llm_settings.poll_minutes(x['id'])) for x in sources.all_sources()]
    return d


def save_settings(body):
    """body: {provider: {provider, base_url, api_key}, roles: {name: {model, effort}}, pipeline: {...}}. A key is write-only."""
    try:
        llm_settings.apply(body if isinstance(body, dict) else {})
    except llm_settings.Err as e:
        raise Err(str(e))
    return settings()


def models():
    """The model ids the saved provider offers: {ok, models, error} (llm.list_models, standard library only)."""
    return llm.list_models()


def test_endpoint():
    """Run `llm.py test` (list the models, then one tool call and one image per distinct model) and return its report."""
    fail = {'endpoint': {'ok': False, 'models_count': 0, 'error': ''}, 'roles': {}}
    try:
        p = subprocess.run([sys.executable, config.script('llm.py'), 'test'], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        fail['endpoint']['error'] = 'the test took longer than 10 minutes'
        return fail
    for line in reversed(p.stdout.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    fail['endpoint']['error'] = ((p.stderr or p.stdout).strip().splitlines() or ['no output'])[-1][:300]
    return fail


def pipeline_status():
    return pipeline.status()


def set_paused(paused):
    llm_settings.set_pipeline(paused=bool(paused))
    return pipeline.status()


def agents():
    """Each role's status (running, idle, stale), its last run and its recent runs."""
    return agent_log.overview()


def _agent_call(fn, *args):
    try:
        return fn(*args)
    except (ValueError, FileNotFoundError) as e:
        raise Err(str(e))


def agent_events(role, log_id, after='0'):
    """The events of one run log after line `after`."""
    return _agent_call(lambda: agent_log.events(role, log_id, max(0, int(after or 0))))


def pipeline_log(lines='200'):
    return {'lines': agent_log.pipeline_tail(int(lines or 200))}


def open_questions(all_=False):
    return questions.all_questions() if all_ else questions.open_questions()


def answer_question(qid, text):
    try:
        return questions.answer(qid, text)
    except questions.Err as e:
        raise Err(str(e))
