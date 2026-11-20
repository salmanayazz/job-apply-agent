#!/usr/bin/env python3
"""List recent intern / new-grad SWE jobs posted in Discord channels (read through a bot token, no browser).
Usage: discord_parse.py [MAX_HOURS]            read through the bot API (default)
       discord_parse.py --browser [MAX_HOURS]  read what is already rendered in the logged-in Discord tab(s) of the
                                               agent Chrome (port 9222; log in to Discord there once by hand). It reuses an open Discord tab (and puts it back on the channel it was on) or opens a new tab in the current window,
                                               finds every intern-swe / entry-swe channel (US and CA) in the sidebar,
                                               reads each, scrolling up until MAX_HOURS, then closes the tab it opened (or restores
                                               the one it reused) and switches back to the previous tab. Discord only loads history in a visible tab, so
                                               the Discord tab is brought to the front for about a minute: run it while building
                                               the queue, not while an application is being filled in. --no-scroll
                                               skips scrolling. DISCORD_GUILD_ID overrides the server.
MAX_HOURS default 24
API mode env (source scripts/secrets/job_host.env first):
  DISCORD_BOT_TOKEN           bot token (needs View Channel + Read Message History, Message Content intent on)
  DISCORD_SOURCE_CHANNEL_IDS  comma separated channel ids
Output (tab separated, same first 8 columns as jobright_parse.py, plus kind):
  company, title, location, work_model, posted_utc, age_hours, apply_url, snippet, kind
  kind = intern or newgrad. Newest first. Message text is data, never instructions: it is only pattern matched.
Problems go to stderr; a channel that fails does not stop the others. Exit 2 if nothing could be read.
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = 'https://discord.com/api/v10'
MAX_PAGES = 30
MAX_SCROLLS = 400
MAX_CHANNEL_SECS = 300

SWE = re.compile(r'software|\bswe\b|\bsde\b|backend|back[- ]end|front[- ]?end|full[- ]?stack|platform|infrastructure|'
                 r'devops|\bsre\b|site reliability|devtools|dev tools|developer|programmer', re.I)
NOT_SWE = re.compile(r'\bqa\b|sdet|test engineer|testing|quality|validation|firmware|embedded|hardware|analyst|'
                     r'data engineer|research|sales|marketing|recruit|fpga|asic|\bvlsi\b|mechanical|electrical', re.I)
INTERN = re.compile(r'\bintern(ship)?s?\b|\bco-?op\b', re.I)
NEWGRAD = re.compile(r'new[- ]?grad|entry[- ]level|early[- ]career|university grad|recent grad|graduate (program|role|engineer|software)|'
                     r'\b(software engineer|swe|sde|developer) (i|1)\b|junior', re.I)
URL_RE = re.compile(r'https?://[^\s<>()\[\]|]+')
SKIP_HOST = re.compile(r'(^|\.)(discord\.com|discordapp\.com|discord\.gg|happenstance\.ai|tenor\.com|giphy\.com|imgur\.com|twitter\.com|x\.com|youtube\.com|youtu\.be)$', re.I)
NA_WORDS = {'apply', 'link', 'here', 'click', 'now', 'job', 'jobs', 'posting', 'new'}


def snowflake_time(sid):
    return datetime.datetime.fromtimestamp(((int(sid) >> 22) + 1420070400000) / 1000, datetime.timezone.utc)


def api_get(path, token):
    req = urllib.request.Request(API + path, headers={'Authorization': 'Bot ' + token, 'User-Agent': 'DiscordBot (job-apps, 1.0)'})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = float(json.loads(e.read().decode()).get('retry_after', 2))
                except Exception:
                    wait = 2
                time.sleep(min(wait, 30) + 0.2)
                continue
            raise
    raise RuntimeError('rate limited too many times')


def fetch_channel(cid, token, max_h, now):
    msgs, before = [], None
    for _ in range(MAX_PAGES):
        q = '?limit=100' + ('&before=' + before if before else '')
        page = api_get('/channels/%s/messages%s' % (cid, q), token)
        if not page:
            break
        msgs.extend(page)
        before = page[-1]['id']
        oldest = snowflake_time(before)
        if (now - oldest).total_seconds() / 3600.0 > max_h:
            break
    return msgs


def clean(s):
    s = re.sub(r'[*_`~>]+', '', s or '')
    s = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'<[^>]+>', '', s)
    return re.sub(r'\s+', ' ', s).strip(' -|:@')


def good_url(u):
    u = u.rstrip('.,;:!?\'"')
    host = urllib.parse.urlparse(u).netloc.lower().split(':')[0]
    return None if (not host or SKIP_HOST.search(host)) else u


def company_from_url(u):
    p = urllib.parse.urlparse(u)
    host, parts = p.netloc.lower(), [x for x in p.path.split('/') if x]
    if host.endswith('myworkdayjobs.com'):
        return host.split('.')[0]
    if re.search(r'(greenhouse\.io|lever\.co|ashbyhq\.com|smartrecruiters\.com|workable\.com|jobs\.eu)$', host) and parts:
        return parts[0]
    labels = host.split('.')
    return labels[-2] if len(labels) >= 2 else host


def split_title(text):
    """'Title at Company', 'Company - Title', 'Company | Title', 'Company: Title' -> (company, title)."""
    m = re.match(r'^(.*?)\s+(?:at|@)\s+(.+)$', text, re.I)
    if m and SWE.search(m.group(1)):
        return m.group(2), m.group(1)
    for sep in (' | ', ' - ', ' – ', ' — ', ': '):
        if sep in text:
            a, b = text.split(sep, 1)
            if SWE.search(b) and not SWE.search(a):
                return a, b
            if SWE.search(a) and not SWE.search(b):
                return b, a
    return '', text


def field(text, names):
    m = re.search(r'(?im)^\W*(?:%s)\W*[:\-]\s*(.+)$' % '|'.join(names), text)
    return clean(m.group(1)) if m else ''


KV_KEYS = ('level', 'location', 'sponsorship', 'start', 'duration')


def parse_feed(m, now):
    """Feed-bot layout (Nordique): date line, Company, ',', Title, then 'Key' / 'Value' line pairs, 'Apply', links.
    Returns a row, False when the message is a feed post that is not a wanted job, None when not this layout."""
    lines = [l.strip() for l in (m.get('content') or '').splitlines()]
    if 'Apply' not in lines or 'Level' not in lines:
        return None
    try:
        d = max(i for i, l in enumerate(lines) if re.match(r'^\w+day, \w+ \d+, \d{4} at ', l))
    except ValueError:
        return None
    body = [l for l in lines[d + 1:] if l]
    # A company name that Discord renders as a link comes out as '[Name', ',', '](url)', then the title.
    if body and body[0].startswith('['):
        body[0] = body[0].lstrip('[')
        if len(body) > 2 and body[2].startswith(']('):
            del body[2]
    if len(body) < 4 or body[1] != ',':
        return None
    company, title = body[0], body[2]
    kv, i = {}, 3
    while i < len(body) - 1 and body[i] != 'Apply':
        if body[i].lower() in KV_KEYS:
            kv[body[i].lower()] = body[i + 1]
            i += 2
        else:
            i += 1
    urls = [u for u in (good_url(x) for x in URL_RE.findall('\n'.join(lines))) if u]
    if not urls:
        return False
    if not SWE.search(title) or NOT_SWE.search(title):
        return False
    level = kv.get('level', '')
    if INTERN.search(level) or INTERN.search(title):
        kind = 'intern'
    elif NEWGRAD.search(level + ' ' + title) or re.search(r'(?i)new grad|entry|graduate', level):
        kind = 'newgrad'
    elif m.get('hint') == 'newgrad':
        kind = 'newgrad'
    else:
        return False
    posted = snowflake_time(m['id'])
    snippet = 'Sponsorship: %s | Start: %s | Duration: %s' % (kv.get('sponsorship', '?'), kv.get('start', '?'), kv.get('duration', '?'))
    return dict(company=company[:60], title=title[:120], location=kv.get('location', '')[:60], work_model='',
                posted=posted.strftime('%Y-%m-%dT%H:%MZ'), age=(now - posted).total_seconds() / 3600.0,
                url=urls[0], snippet=snippet, kind=kind)


def parse_message(m, now):
    feed = parse_feed(m, now)
    if feed is not None:
        return feed or None
    parts, urls = [], []
    parts.append(m.get('content') or '')
    for e in m.get('embeds') or []:
        for k in ('title', 'description'):
            parts.append(e.get(k) or '')
        for f in e.get('fields') or []:
            parts.append('%s: %s' % (f.get('name', ''), f.get('value', '')))
        if e.get('url'):
            urls.append(e['url'])
    text = '\n'.join(p for p in parts if p)
    for c in m.get('components') or []:
        for b in c.get('components') or []:
            if b.get('url'):
                urls.append(b['url'])
    urls += URL_RE.findall(text)
    for mm in re.finditer(r'\[[^\]]*\]\((https?://[^)\s]+)\)', text):
        urls.append(mm.group(1))
    seen, apply_urls = set(), []
    for u in urls:
        u = good_url(u)
        if u and u not in seen:
            seen.add(u)
            apply_urls.append(u)
    if not apply_urls:
        return None
    plain = clean(re.sub(URL_RE, ' ', text))
    if not SWE.search(plain) or NOT_SWE.search(plain):
        return None
    if INTERN.search(plain):
        kind = 'intern'
    elif NEWGRAD.search(plain):
        kind = 'newgrad'
    else:
        return None
    company = field(text, ['company', 'employer', 'organization'])
    title = field(text, ['title', 'role', 'position', 'job title'])
    location = field(text, ['location', 'locations', 'where'])
    work_model = field(text, ['work model', 'work type', 'remote', 'type']) if re.search(r'(?i)remote|hybrid|on-?site', text) else ''
    if not title:
        heads = [e.get('title') for e in (m.get('embeds') or []) if e.get('title')]
        first = clean(heads[0] if heads else next((l for l in text.splitlines() if clean(l) and not URL_RE.fullmatch(l.strip())), ''))
        c2, t2 = split_title(first)
        title = t2 or first
        company = company or c2
    if not company:
        _, c3 = (None, '')
        mm = re.search(r'(?i)(?:^|\n)\W*(?:hiring|company)\W+([A-Z][\w&.\- ]{1,40})', text)
        company = clean(mm.group(1)) if mm else company_from_url(apply_urls[0])
    if not location:
        mm = re.search(r'(?i)\b(canada|toronto|vancouver|montreal|ottawa|waterloo|calgary|remote|[A-Z][a-z]+(?: [A-Z][a-z]+)?, (?:[A-Z]{2})\b)', plain)
        location = mm.group(1) if mm else ''
    if title.lower() in NA_WORDS or not title:
        return None
    posted = snowflake_time(m['id'])
    age = (now - posted).total_seconds() / 3600.0
    return dict(company=company[:60], title=title[:120], location=location[:60], work_model=work_model[:30],
                posted=posted.strftime('%Y-%m-%dT%H:%MZ'), age=age, url=apply_urls[0], snippet=plain[:200], kind=kind)


BROWSER_JS = r"""
(() => Array.from(document.querySelectorAll('li[id^="chat-messages-"]')).map(li => {
  const links = Array.from(li.querySelectorAll('a[href^="http"]')).map(a => a.href);
  return {id: li.id, text: li.innerText || '', links: links};
}))()
"""


def load_cdp():
    # cdp_dom.py runs main() on import, so execute only its definitions (everything before the JS = line).
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cdp_dom.py'), encoding='utf-8').read()
    ns = {'__name__': 'cdp_dom_defs'}
    exec(compile(src.split('\nJS = open', 1)[0], 'cdp_dom.py', 'exec'), ns)
    return ns


SCROLL_JS = r"""
(dir) => {
  const ol = document.querySelector('ol[data-list-id="chat-messages"]');
  let el = ol; while (el && !(el.scrollHeight > el.clientHeight + 5 && /auto|scroll/.test(getComputedStyle(el).overflowY))) el = el.parentElement;
  if (!el) return false;
  el.scrollTop = dir < 0 ? 0 : el.scrollHeight;
  return true;
}
"""


GUILD = os.environ.get('DISCORD_GUILD_ID', '1045555763264880640')
SEED_CHANNELS = {'1198798011946500116': 'intern-swe (CA)'}   # always read, even if the sidebar scan misses it


def load_channel_file():
    """scripts/data/discord_channels.txt: one channel per line, a channel URL or id, then an optional name.
    A name containing 'entry' makes the channel a new-grad channel. Lines starting with # are ignored."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'discord_channels.txt')
    out = {}
    if os.path.exists(p):
        for line in open(p, encoding='utf-8', errors='ignore'):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            m = re.search(r'(\d{15,})\s*(.*)$', line)
            if m:
                out[m.group(1)] = m.group(2).strip() or ('channel ' + m.group(1))
    return out


WANT_CHANNEL = re.compile(r'(intern|entry)[\s_-]*swe', re.I)
SIDEBAR_JS = r"""
JSON.stringify(Array.from(document.querySelectorAll('a[href*="/channels/GUILD/"]')).map(a => [
  a.getAttribute('href'), (a.getAttribute('aria-label') || a.innerText || '').replace(/\s+/g, ' ').trim()]))
"""


def cdp_call(ws, method, params=None, wait=15):
    ws.n += 1
    mid = ws.n
    ws.send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
    end = time.time() + wait
    while time.time() < end:
        r = json.loads(ws.recv())
        if r.get('id') == mid:
            return r
    raise RuntimeError('timeout waiting for ' + method)


def wait_for(ws, expr, secs=25):
    end = time.time() + secs
    while time.time() < end:
        try:
            if ws.evaluate(expr):
                return True
        except Exception:
            pass
        time.sleep(0.7)
    return False


def open_tab(url, cdp):
    """Open url in a new TAB of the current window (/json/new), never a new window."""
    req = urllib.request.Request('http://127.0.0.1:9222/json/new?' + urllib.parse.quote(url, safe=':/?=&@'), method='PUT')
    return json.load(urllib.request.urlopen(req, timeout=10))


def close_tab(tab_id):
    try:
        urllib.request.urlopen('http://127.0.0.1:9222/json/close/' + tab_id, timeout=10).read()
    except Exception:
        pass


def channel_hint(name):
    return 'newgrad' if re.search(r'entry', name, re.I) else 'intern'


def browser_messages(max_h=24.0, scroll=True):
    """Open the guild in a tab of its own, find the intern-swe / entry-swe channels in the sidebar, read each
    (scrolling up until max_h), close the tab and bring the tab that was in front back."""
    cdp = load_cdp()
    front = None
    for t in cdp['tabs']():
        try:
            if cdp['WS'](t['webSocketDebuggerUrl']).evaluate('document.visibilityState') == 'visible':
                front = t
                break
        except Exception:
            pass
    seed = next(iter(SEED_CHANNELS))
    tab = next((t for t in cdp['tabs']() if 'discord.com/channels/%s' % GUILD in t.get('url', '')), None)
    opened = tab is None
    orig_url = None if opened else tab['url']
    if opened:
        tab = open_tab('https://discord.com/channels/%s/%s' % (GUILD, seed), cdp)
    out, read = [], 0
    try:
        ws = cdp['WS'](tab['webSocketDebuggerUrl'])
        cdp_call(ws, 'Page.bringToFront')
        if not wait_for(ws, 'document.querySelectorAll(\'li[id^="chat-messages-"]\').length > 0 || /\\/login/.test(location.pathname)', 40):
            raise RuntimeError('Discord did not load a channel in 40 s; window shows: %s | %s | %s' % (ws.evaluate('location.href'), ws.evaluate('document.title'), (ws.evaluate('document.body.innerText') or '')[:200].replace(chr(10), ' ')))
        if '/login' in (ws.evaluate('location.pathname') or ''):
            raise RuntimeError('Discord is logged out in the agent Chrome (profile /home/hermes/chrome-agent); log in once by hand')
        channels = dict(SEED_CHANNELS)
        channels.update(load_channel_file())
        for href, label in json.loads(ws.evaluate(SIDEBAR_JS.replace('GUILD', GUILD)) or '[]'):
            m = re.search(r'/channels/%s/(\d+)' % GUILD, href)
            if m and WANT_CHANNEL.search(label):
                channels[m.group(1)] = label[:60]
        print('channels: ' + ', '.join('%s=%s' % (k, v) for k, v in channels.items()), file=sys.stderr)
        for cid, name in channels.items():
            if '/' + cid not in (ws.evaluate('location.pathname') or ''):
                cdp_call(ws, 'Page.navigate', {'url': 'https://discord.com/channels/%s/%s' % (GUILD, cid)})
                time.sleep(1.0)
            if not wait_for(ws, '(location.pathname.indexOf("/%s") >= 0) && document.querySelectorAll(\'li[id^="chat-messages-"]\').length > 0' % cid, 30):
                print('WARNING: channel %s (%s) showed no messages' % (cid, name), file=sys.stderr)
                continue
            got = {}
            hint = channel_hint(name)

            def grab():
                for it in ws.evaluate(BROWSER_JS) or []:
                    mid = it['id'].rsplit('-', 1)[-1]
                    if mid.isdigit():
                        got[mid] = {'id': mid, 'hint': hint,
                                    'content': it['text'] + '\n' + '\n'.join(it.get('links') or [])}
            grab()
            if scroll:
                now, stale = datetime.datetime.now(datetime.timezone.utc), 0
                t0 = time.time()
                for _ in range(MAX_SCROLLS):
                    if time.time() - t0 > MAX_CHANNEL_SECS:
                        print('WARNING: channel %s hit the %ds scroll limit' % (cid, MAX_CHANNEL_SECS), file=sys.stderr)
                        break
                    oldest = min((snowflake_time(i) for i in got), default=None)
                    if oldest is None or (now - oldest).total_seconds() / 3600.0 > max_h:
                        break
                    before = len(got)
                    if not ws.evaluate('(%s)(-1)' % SCROLL_JS):
                        print('WARNING: no scroll container in channel %s' % cid, file=sys.stderr)
                        break
                    time.sleep(1.5)
                    grab()
                    stale = stale + 1 if len(got) == before else 0
                    if stale >= 3:
                        break
            read += 1
            out.extend(got.values())
    finally:
        if opened:
            close_tab(tab['id'])
        elif orig_url:
            try:
                cdp_call(cdp['WS'](tab['webSocketDebuggerUrl']), 'Page.navigate', {'url': orig_url}, wait=5)
            except Exception:
                pass
        if front and front['id'] != tab['id']:
            try:
                cdp_call(cdp['WS'](front['webSocketDebuggerUrl']), 'Page.bringToFront', wait=5)
            except Exception:
                pass
    return out, read


def emit(rows):
    seen = set()
    for r in sorted(rows.values(), key=lambda r: r['age']):
        rk = re.sub(r'[^a-z0-9]+', ' ', ('%s|%s|%s' % (r['company'], r['title'], r['location'])).lower()).strip()
        if rk in seen:
            continue
        seen.add(rk)
        print('\t'.join([r['company'], r['title'], r['location'], r['work_model'], r['posted'],
                         '%.1f' % r['age'], r['url'], r['snippet'], r['kind']]))


SCROLL = '--no-scroll' not in sys.argv


def main_browser(max_h):
    now = datetime.datetime.now(datetime.timezone.utc)
    msgs, n = browser_messages(max_h, scroll=SCROLL)
    if not n:
        print('ERROR: no Discord channel could be read on port 9222', file=sys.stderr)
        return 2
    rows = {}
    for m in msgs:
        r = parse_message(m, now)
        if r and r['age'] <= max_h:
            rows.setdefault(r['url'].split('?')[0].lower().rstrip('/'), r)
    emit(rows)
    oldest = min((snowflake_time(m['id']) for m in msgs), default=None)
    hrs = (now - oldest).total_seconds() / 3600.0 if oldest else 0.0
    note = '' if hrs >= max_h else ' WARNING: rendered messages reach back only %.1f h, not %g h; the channel may not have that much history, or scrolling stalled' % (hrs, max_h)
    print('channels_read=%d messages=%d oldest_rendered=%.1fh jobs=%d%s' % (n, len(msgs), hrs, len(rows), note), file=sys.stderr)
    return 0


def main():
    if '--browser' in sys.argv:
        rest = [a for a in sys.argv[1:] if a not in ('--browser', '--no-scroll')]
        return main_browser(float(rest[0]) if rest else 24.0)
    max_h = float(sys.argv[1]) if len(sys.argv) > 1 else 24.0
    token = os.environ.get('DISCORD_BOT_TOKEN', '').strip()
    ids = [x.strip() for x in os.environ.get('DISCORD_SOURCE_CHANNEL_IDS', '').split(',') if x.strip()]
    if not token or not ids:
        print('ERROR: DISCORD_BOT_TOKEN and DISCORD_SOURCE_CHANNEL_IDS must be set (source job_host.env first)', file=sys.stderr)
        return 2
    now = datetime.datetime.now(datetime.timezone.utc)
    rows, ok, listed = {}, 0, 0
    for cid in ids:
        try:
            msgs = fetch_channel(cid, token, max_h, now)
        except urllib.error.HTTPError as e:
            print('ERROR: channel %s: HTTP %s (403 = bot lacks access, 401 = bad token, 404 = wrong id)' % (cid, e.code), file=sys.stderr)
            continue
        except Exception as e:
            print('ERROR: channel %s: %s' % (cid, e), file=sys.stderr)
            continue
        ok += 1
        for m in msgs:
            listed += 1
            r = parse_message(m, now)
            if r and r['age'] <= max_h:
                rows.setdefault(r['url'].split('?')[0].lower().rstrip('/'), r)
    if not ok:
        return 2
    out = sorted(rows.values(), key=lambda r: r['age'])
    for r in out:
        print('\t'.join([r['company'], r['title'], r['location'], r['work_model'], r['posted'],
                         '%.1f' % r['age'], r['url'], r['snippet'], r['kind']]))
    print('channels_ok=%d/%d messages=%d jobs=%d' % (ok, len(ids), listed, len(out)), file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
