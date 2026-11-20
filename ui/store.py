"""Core of the application review UI. Standard library only.

Everything (CLI, HTTP API, web page) goes through this module.
Source of truth for *what was applied to*: scripts/data/applied_jobs.txt (read-only here).
Our own state lives in ui/data/apps/<id>/ (meta.json, page.html, resume.pdf).
"""
import email
import email.policy
import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import base64

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), 'scripts')
SRC_DIR = os.environ.get('JOB_APPS_DATA_DIR') or os.path.join(SCRIPTS, 'data')
APPLIED = os.path.join(SRC_DIR, 'applied_jobs.txt')
RESUME_TXT = os.path.join(SRC_DIR, 'resume_facts.txt')
DEFAULT_RESUME = os.path.expanduser('~/Documents/resume.pdf')
UI_DATA = os.environ.get('JOB_APPS_UI_DATA') or os.path.join(HERE, 'data')
APPS = os.path.join(UI_DATA, 'apps')
VERDICTS = ('unreviewed', 'success', 'failure')


class Err(Exception):
    pass


def _dir(app_id):
    if not re.fullmatch(r'[0-9a-f]{12}', app_id or ''):
        raise Err('bad id: %r' % app_id)
    return os.path.join(APPS, app_id)


def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def app_id_for(url):
    return hashlib.sha1(url.strip().encode()).hexdigest()[:12]


def sync():
    """Create meta.json for new lines of applied_jobs.txt. Never touches verdict/notes. Returns count added."""
    os.makedirs(APPS, exist_ok=True)
    added = 0
    if not os.path.exists(APPLIED):
        return 0
    with open(APPLIED, encoding='utf-8') as f:
        for line in f:
            parts = [p.strip() for p in line.rstrip('\n').split('|')]
            # time | company | role | listing url | url key | role key   (role may not contain '|')
            if len(parts) < 4 or not parts[3].startswith('http'):
                continue
            aid = app_id_for(parts[3])
            d = _dir(aid)
            if os.path.exists(os.path.join(d, 'meta.json')):
                continue
            os.makedirs(d, exist_ok=True)
            _write_json(os.path.join(d, 'meta.json'), {
                'id': aid, 'applied_at': parts[0], 'company': parts[1], 'role': parts[2],
                'url': parts[3], 'verdict': 'unreviewed', 'notes': '',
                'snapshot_at': None, 'resume_at': None, 'updated_at': None})
            added += 1
    return added


def _load(aid):
    p = os.path.join(_dir(aid), 'meta.json')
    if not os.path.exists(p):
        raise Err('no such application: %s' % aid)
    with open(p, encoding='utf-8') as f:
        m = json.load(f)
    d = _dir(aid)
    m['has_page'] = os.path.exists(os.path.join(d, 'page.html'))
    m['has_resume'] = os.path.exists(os.path.join(d, 'resume.pdf'))
    return m


def list_apps(verdict=None):
    sync()
    out = []
    for aid in sorted(os.listdir(APPS)):
        if os.path.exists(os.path.join(APPS, aid, 'meta.json')):
            m = _load(aid)
            if verdict is None or m['verdict'] == verdict:
                out.append(m)
    out.sort(key=lambda m: m['applied_at'], reverse=True)
    return out


def html_to_text(s):
    s = re.sub(r'(?is)<(script|style|noscript|svg)\b.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section)>', '\n', s)
    s = re.sub(r'(?s)<[^>]+>', ' ', s)
    s = html.unescape(s)
    s = re.sub(r'[ \t\r\f\v]+', ' ', s)
    return re.sub(r'\n\s*\n+', '\n', s).strip()


def get(aid, text=True):
    sync()
    m = _load(aid)
    if text:
        d = _dir(aid)
        if m['has_page']:
            with open(os.path.join(d, 'page.html'), encoding='utf-8', errors='replace') as f:
                m['page_text'] = html_to_text(f.read())
        else:
            m['page_text'] = None
        m['resume_text'] = None
        if os.path.exists(RESUME_TXT):
            with open(RESUME_TXT, encoding='utf-8', errors='replace') as f:
                m['resume_text'] = f.read()
    return m


def set_review(aid, verdict=None, notes=None):
    m = _load(aid)
    if verdict is not None:
        if verdict not in VERDICTS:
            raise Err('verdict must be one of %s' % ', '.join(VERDICTS))
        m['verdict'] = verdict
    if notes is not None:
        m['notes'] = notes
    m['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    m.pop('has_page', None)
    m.pop('has_resume', None)
    _write_json(os.path.join(_dir(aid), 'meta.json'), m)
    return _load(aid)


def _touch(aid, key):
    m = _load(aid)
    m[key] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    m.pop('has_page', None)
    m.pop('has_resume', None)
    _write_json(os.path.join(_dir(aid), 'meta.json'), m)


def attach_resume(aid, path=None):
    _load(aid)
    src = os.path.expanduser(path or DEFAULT_RESUME)
    if not os.path.isfile(src):
        raise Err('resume file not found: %s' % src)
    shutil.copyfile(src, os.path.join(_dir(aid), 'resume.pdf'))
    _touch(aid, 'resume_at')
    return _load(aid)


# ---- job page snapshot -------------------------------------------------------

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

    # inline stylesheets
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


def save_page(aid, page_html):
    _load(aid)
    with open(os.path.join(_dir(aid), 'page.html'), 'w', encoding='utf-8') as f:
        f.write(page_html)
    _touch(aid, 'snapshot_at')
    return _load(aid)


def snapshot(aid, html_file=None, tab=None, navigate=True):
    """Capture the job page of application `aid`. Either from an HTML/MHTML file or from the agent Chrome (CDP)."""
    m = _load(aid)
    if html_file:
        with open(os.path.expanduser(html_file), 'rb') as f:
            raw = f.read()
        if raw.lstrip()[:5].lower() == b'from:' or b'MIME-Version' in raw[:2000]:
            return save_page(aid, mhtml_to_html(raw))
        return save_page(aid, raw.decode('utf-8', 'replace'))
    sys.path.insert(0, SCRIPTS)
    import cdp_act
    ts = cdp_act.pages()
    if not ts:
        raise Err('Chrome has no tabs (is the agent Chrome running on :9222? scripts/start_agent_chrome.sh)')
    t = ts[tab if tab is not None else 0]
    ws = cdp_act.WS(t['webSocketDebuggerUrl'])
    if navigate:
        ws.call('Page.navigate', {'url': m['url']})
        end = time.time() + 25
        time.sleep(1)
        while time.time() < end:
            try:
                if ws.eval('document.readyState') == 'complete':
                    break
            except Exception:
                pass
            time.sleep(0.5)
        time.sleep(2)
    # scroll to trigger lazy content, then back
    try:
        ws.eval('window.scrollTo(0, document.body.scrollHeight)')
        time.sleep(1)
        ws.eval('window.scrollTo(0, 0)')
    except Exception:
        pass
    r = ws.call('Page.captureSnapshot', {'format': 'mhtml'})
    return save_page(aid, mhtml_to_html(r['data'].encode('utf-8', 'surrogateescape')))


def next_unreviewed():
    for m in reversed(list_apps()):  # oldest first
        if m['verdict'] == 'unreviewed':
            return m
    return None
