#!/usr/bin/env python3
"""Drive the VM Chrome through its remote debugging port (127.0.0.1:9222). Standard library only.
No VNC and no screen coordinates: elements are found in the DOM and clicked with real browser input events.

Every command acts on the visible tab unless --tab N is given (N = index from `tabs`).

  tabs                                   list tabs (index, id, visible, title, url)
  new URL                                open URL in a new tab
  activate / close                       bring the target tab to the front / close it
  goto URL                               navigate the target tab and wait for it to load
  click  --text "Apply" | --sel CSS | --xy X Y   [--nth N] [--force]   (--force = script click, use when the tool warns another element covers the target)
  href   --text "Original Job Post" | --sel CSS                  print the link destination without clicking
  type   --label "Email" | --sel CSS   --value "text"            [--clear]
  type   --label "Password" --secret password [--site HOST] [--clear]   (password chosen per site by creds.py; never printed)
  type   --label "Email" --secret email                              (JOB_EMAIL)
  type   --label "Password" --env-file FILE --env-key KEY [--clear]   (older way: one key from an env file)
  key    Enter|Tab|Escape|Backspace|Delete|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|PageDown|PageUp|Home|End|Space
  scroll DY | top | bottom               DY in pixels, positive = down
  select --label "Country" | --sel CSS   --value "Canada"        (native <select>: matches option text or value)
  check  --label "I agree" | --sel CSS   [--off]                 (checkbox / radio)
  upload --sel "input[type=file]" --file /path/to/file
  dropdown --label "Phone Device Type" --value "Mobile"       custom (non-native) dropdown: opens it, waits for the options, clicks the match.
                                                              --value accepts alternatives: "British Columbia|BC". On failure it prints the options it saw.
  shot   [PATH] [--full]                 save a PNG screenshot (default /home/hermes/scratch/shot.png)
  wait   [--text T] [--sel CSS] [--seconds N] [--timeout 15]

Typed values are never echoed back; the tool reports only lengths and whether '@' arrived.
Anything inside a cross-origin iframe cannot be reached from here; use VNC for those.
"""
import argparse
import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import creds  # per-site passwords; see creds.py
import metrics  # success/failure event log; see metrics.py

PORT = 9222


def http(path, method='GET'):
    req = urllib.request.Request('http://127.0.0.1:%d%s' % (PORT, path), method=method)
    return urllib.request.urlopen(req, timeout=10).read().decode('utf-8', 'replace')


def pages():
    return [t for t in json.loads(http('/json/list')) if t.get('type') == 'page']


class WS:
    def __init__(self, url):
        hostport, path = url[5:].split('/', 1)
        host, port = hostport.split(':')
        self.s = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ('GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (path, hostport, key))
        self.s.sendall(req.encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError('websocket handshake failed')
            buf += chunk
        head, self.rest = buf.split(b'\r\n\r\n', 1)
        if b' 101 ' not in head.split(b'\r\n')[0]:
            raise RuntimeError('websocket upgrade refused: ' + head.split(b'\r\n')[0].decode())
        self.n = 0

    def _read(self, n):
        while len(self.rest) < n:
            chunk = self.s.recv(1 << 20)
            if not chunk:
                raise RuntimeError('connection closed')
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def _send(self, text):
        data = text.encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack('>H', n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack('>Q', n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        msg = b''
        while True:
            b1, b2 = self._read(2)
            op, fin, n = b1 & 0x0F, b1 & 0x80, b2 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            payload = self._read(n)
            if op == 8:
                raise RuntimeError('connection closed by Chrome')
            if op in (9, 10):
                continue
            msg += payload
            if fin:
                return msg.decode('utf-8', 'replace')

    def call(self, method, params=None):
        self.n += 1
        mid = self.n
        self._send(json.dumps({'id': mid, 'method': method, 'params': params or {}}))
        while True:
            r = json.loads(self._recv())
            if r.get('id') == mid:
                if 'error' in r:
                    raise RuntimeError('%s: %s' % (method, r['error'].get('message')))
                return r.get('result', {})

    def eval(self, expression, by_value=True):
        res = self.call('Runtime.evaluate', {'expression': expression, 'returnByValue': by_value})
        if 'exceptionDetails' in res:
            d = res['exceptionDetails']
            raise RuntimeError('page script error: ' + str((d.get('exception') or {}).get('description') or d.get('text')))
        return res['result'].get('value') if by_value else res['result']


FIND_JS = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'find.js'), encoding='utf-8').read()

KEYS = {
    'Enter': (13, 'Enter', '\r'), 'Tab': (9, 'Tab', ''), 'Escape': (27, 'Escape', ''),
    'Backspace': (8, 'Backspace', ''), 'Delete': (46, 'Delete', ''), 'ArrowUp': (38, 'ArrowUp', ''),
    'ArrowDown': (40, 'ArrowDown', ''), 'ArrowLeft': (37, 'ArrowLeft', ''), 'ArrowRight': (39, 'ArrowRight', ''),
    'PageDown': (34, 'PageDown', ''), 'PageUp': (33, 'PageUp', ''), 'Home': (36, 'Home', ''),
    'End': (35, 'End', ''), 'Space': (32, 'Space', ' '),
}


def pick(args):
    ts = pages()
    if not ts:
        raise RuntimeError('no tabs open')
    if args.tab is not None:
        t = ts[args.tab]
        return t, WS(t['webSocketDebuggerUrl'])
    for t in ts:
        try:
            ws = WS(t['webSocketDebuggerUrl'])
            if ws.eval('document.visibilityState') == 'visible':
                return t, ws
        except Exception:
            continue
    t = ts[0]
    return t, WS(t['webSocketDebuggerUrl'])


def state(ws):
    try:
        s = json.loads(ws.eval("JSON.stringify({u: location.href, t: document.title, y: Math.round(scrollY),"
                               " h: document.documentElement.scrollHeight, v: innerHeight, r: document.readyState})"))
        bottom = s['y'] + s['v'] >= s['h'] - 2
        print('-> %s | %s | scrollY=%d/%d at_bottom=%s ready=%s tabs=%d' % (
            s['u'][:150], s['t'][:70], s['y'], s['h'], bottom, s['r'], len(pages())))
    except Exception as e:
        print('-> (state unavailable: %s)' % e)


def find(ws, args):
    spec = {'sel': args.sel, 'label': args.label, 'text': args.text, 'nth': args.nth or 0, 'near': getattr(args, 'near', None)}
    info = ws.eval('(%s)(%s)' % (FIND_JS, json.dumps(spec)))
    if not info or not info.get('found'):
        what = args.sel or args.label or args.text
        raise RuntimeError('no visible element matches %r (try cdp_dom.py to list buttons and fields)' % what)
    return info


def mouse_click(ws, x, y):
    ws.call('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': x, 'y': y})
    time.sleep(0.05)
    ws.call('Input.dispatchMouseEvent', {'type': 'mousePressed', 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})
    time.sleep(0.05)
    ws.call('Input.dispatchMouseEvent', {'type': 'mouseReleased', 'x': x, 'y': y, 'button': 'left', 'clickCount': 1})


def press(ws, name):
    vk, code, text = KEYS[name]
    base = {'key': name if name != 'Space' else ' ', 'code': code, 'windowsVirtualKeyCode': vk, 'nativeVirtualKeyCode': vk}
    down = dict(base, type='keyDown' if text else 'rawKeyDown')
    if text:
        down['text'] = text
    ws.call('Input.dispatchKeyEvent', down)
    ws.call('Input.dispatchKeyEvent', dict(base, type='keyUp'))


def read_secret(args):
    if args.value is not None:
        return args.value
    if args.env_file and args.env_key:
        path = os.path.expanduser(args.env_file)
        for line in open(path, encoding='utf-8'):
            line = line.strip()
            if line.startswith(args.env_key + '='):
                v = line.split('=', 1)[1].strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
                    v = v[1:-1]
                return v
        raise RuntimeError('%s not found in %s' % (args.env_key, args.env_file))
    raise RuntimeError('give --value, or --env-file and --env-key')


def cmd_tabs(args):
    for i, t in enumerate(pages()):
        vis = '?'
        try:
            vis = WS(t['webSocketDebuggerUrl']).eval('document.visibilityState')
        except Exception:
            pass
        print('%d | %s | %s | %s | %s' % (i, t['id'], vis, t['title'][:60], t['url'][:120]))


def cmd_new(args):
    t = json.loads(http('/json/new?' + args.url, 'PUT'))
    print('opened tab id=%s' % t['id'])
    time.sleep(1.5)
    cmd_tabs(args)


def cmd_activate(args):
    t, ws = pick(args)
    http('/json/activate/' + t['id'])
    print('activated %s' % t['id'])


def cmd_close(args):
    t, ws = pick(args)
    http('/json/close/' + t['id'])
    print('closed %s' % t['id'])


def cmd_goto(args):
    t, ws = pick(args)
    ws.call('Page.navigate', {'url': args.url})
    end = time.time() + 25
    time.sleep(0.8)
    while time.time() < end:
        try:
            if ws.eval('document.readyState') == 'complete':
                break
        except Exception:
            pass
        time.sleep(0.5)
    state(ws)


def cmd_click(args):
    t, ws = pick(args)
    if args.xy:
        x, y = args.xy
        print('click at viewport %d,%d' % (x, y))
    else:
        info = find(ws, args)
        x, y = info['x'], info['y']
        print('click %s %r at viewport %d,%d (matches=%d)' % (info['tag'], info['text'], x, y, info['count']))
        if info['disabled']:
            print('WARNING: element is disabled')
        if info['covered']:
            print('WARNING: another element covers that point: %s' % info['covered_by'])
        if info.get('overlay'):
            print('note: a click overlay (for example Workday click_filter) sits on this control; that is normal and the click goes to it')
    if args.force and not args.xy:
        ws.eval("(() => { const e = window.__act; if (e) e.click(); return 1; })()")
        print('forced element.click() (script click, not a real mouse event)')
    else:
        mouse_click(ws, x, y)
    time.sleep(0.8)
    state(ws)


def cmd_href(args):
    t, ws = pick(args)
    info = find(ws, args)
    h = ws.eval("(() => { const e = window.__act; const a = e.closest ? e.closest('a') : null;"
                " return JSON.stringify({href: (a && a.href) || e.href || '', target: (a && a.target) || e.target || ''}); })()")
    h = json.loads(h)
    if not h['href']:
        raise RuntimeError('matched %s %r has no link href' % (info['tag'], info['text']))
    print('href: %s (target=%s)' % (h['href'], h['target'] or 'same tab'))


def cmd_type(args):
    t, ws = pick(args)
    note = ''
    if args.secret:
        host = args.site or ws.eval('location.hostname') or ''
        value, label = creds.resolve(args.secret, host)
        note = '; %s taken from %s (host %r)' % (args.secret, label, host)
    else:
        value = read_secret(args)
    info = find(ws, args)
    print('field %s type=%s at viewport %d,%d' % (info['tag'], info['type'], info['x'], info['y']))
    mouse_click(ws, info['x'], info['y'])
    ws.eval("(() => { const e = window.__act; if (e) e.focus(); return 1; })()")
    if args.clear:
        ws.eval("(() => { const e = window.__act; if (e && e.select) e.select(); else document.execCommand('selectAll'); return 1; })()")
        press(ws, 'Delete')
    if value:
        foc = ws.eval("(() => { const e = window.__act; let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;"
                      " if (a && a.tagName === 'IFRAME') return 'iframe';"
                      " return (!e || a === e || e.contains(a) || a.contains(e)) ? 'ok' : (a ? a.tagName + ' ' + (a.getAttribute('aria-label') || a.placeholder || a.name || a.className || '').toString().slice(0, 50) : 'none'); })()")
        if foc not in ('ok', 'iframe'):
            metrics.log('type', False, why='focus_elsewhere', focus=foc, label=args.label or '')
            raise RuntimeError('focus is on a different element (%s), not the target; nothing typed. An open dropdown or popup is probably stealing focus: press Escape (cdp_act.py key Escape), click the target again, or for an address/city autocomplete type then pick the suggestion' % foc)
        ws.call('Input.insertText', {'text': value})
    out = ws.eval("(() => { const e = window.__act; const v = (e.value !== undefined ? e.value : e.innerText) || '';"
                  " return JSON.stringify({len: v.length, at: v.includes('@')}); })()")
    o = json.loads(out)
    print('typed %d chars; field now holds %d chars%s%s' % (len(value), o['len'], '; contains @' if o['at'] else '', note))
    state(ws)


def cmd_key(args):
    t, ws = pick(args)
    if args.name not in KEYS:
        raise RuntimeError('unknown key %r; choose from %s' % (args.name, ', '.join(KEYS)))
    press(ws, args.name)
    time.sleep(0.4)
    state(ws)


def cmd_scroll(args):
    t, ws = pick(args)
    if args.amount == 'top':
        ws.eval('window.scrollTo(0, 0)')
    elif args.amount == 'bottom':
        ws.eval('window.scrollTo(0, document.documentElement.scrollHeight)')
    else:
        dy = float(args.amount)
        w = ws.eval('innerWidth')
        h = ws.eval('innerHeight')
        ws.call('Input.dispatchMouseEvent', {'type': 'mouseWheel', 'x': int(w / 2), 'y': int(h / 2), 'deltaX': 0, 'deltaY': dy})
    time.sleep(0.5)
    state(ws)


def cmd_select(args):
    t, ws = pick(args)
    info = find(ws, args)
    if info['tag'] != 'select':
        raise RuntimeError('not a native <select> (it is %s); click it and click the option instead' % info['tag'])
    r = ws.eval("""((want) => { const e = window.__act; const w = want.trim().toLowerCase();
      let opt = [...e.options].find(o => o.text.trim().toLowerCase() === w || o.value.toLowerCase() === w)
             || [...e.options].find(o => o.text.trim().toLowerCase().includes(w));
      if (!opt) return JSON.stringify({ok: false, options: [...e.options].map(o => o.text.trim()).slice(0, 25)});
      e.value = opt.value; e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));
      return JSON.stringify({ok: true, chosen: opt.text.trim()}); })(%s)""" % json.dumps(args.value))
    r = json.loads(r)
    if not r['ok']:
        raise RuntimeError('no option matches %r; options: %s' % (args.value, r['options']))
    print('selected %r' % r['chosen'])
    state(ws)


CHECKED_JS = """(() => { const e = window.__act; if (!e) return null;
  if (typeof e.checked === 'boolean' && /^(radio|checkbox)$/.test(e.type || '')) return e.checked;
  let c = e; for (let i = 0; i < 4 && c; i++, c = c.parentElement) { const a = c.getAttribute && c.getAttribute('aria-checked'); if (a) return a === 'true'; }
  return null; })()"""


def cmd_check(args):
    """Tick/untick a checkbox or pick a radio, then VERIFY the page's state; falls back from a real click to the label to element.click()."""
    t, ws = pick(args)
    info = find(ws, args)
    want = not args.off
    now = ws.eval(CHECKED_JS)
    if now == want:
        print('already %s' % ('checked' if want else 'unchecked'))
        metrics.log('check', True, how='already', host=ws.eval('location.hostname'))
        state(ws)
        return
    how = 'mouse click'
    mouse_click(ws, info['x'], info['y'])
    time.sleep(0.4)
    now = ws.eval(CHECKED_JS)
    if now != want and now is not None:
        how = 'label click'
        ws.eval("(() => { const e = window.__act; const l = e.labels && e.labels[0] || e.closest('label'); if (l) l.click(); return 1; })()")
        time.sleep(0.4)
        now = ws.eval(CHECKED_JS)
    if now != want and now is not None:
        how = 'element.click()'
        ws.eval("(() => { window.__act.click(); return 1; })()")
        time.sleep(0.4)
        now = ws.eval(CHECKED_JS)
    if now != want and now is not None:
        how = 'set checked + events'
        ws.eval("(() => { const e = window.__act; e.checked = %s; for (const n of ['input', 'change', 'click']) e.dispatchEvent(new Event(n, {bubbles: true})); return 1; })()" % ('true' if want else 'false'))
        time.sleep(0.4)
        now = ws.eval(CHECKED_JS)
    host = ws.eval('location.hostname')
    if now is None:
        print('clicked (%s); this control exposes no checked state, so confirm with a screenshot' % how)
        metrics.log('check', True, how=how + ' unverified', host=host)
    elif now == want:
        print('now %s (via %s)' % ('checked' if want else 'unchecked', how))
        metrics.log('check', True, how=how, host=host)
    else:
        metrics.log('check', False, why='state did not change after 4 methods', host=host)
        print('ERROR: still %s after mouse click, label click, element.click() and setting it directly. Take a screenshot to see what the page shows, and read any validation message; if the page shows the right choice, move on.' % ('checked' if now else 'unchecked'))
        sys.exit(1)
    state(ws)


UPLOAD_FIND_JS = """(function(s){ const roots = [document];
  (function add(r, d){ for (const e of r.querySelectorAll('*')) {
      if (e.shadowRoot) { roots.push(e.shadowRoot); add(e.shadowRoot, d); }
      if ((e.tagName === 'IFRAME' || e.tagName === 'FRAME') && d < 4) { try { const cd = e.contentDocument; if (cd && cd.documentElement) { roots.push(cd); add(cd, d + 1); } } catch (x) {} } } })(document, 0);
  const all = []; for (const r of roots) for (const e of r.querySelectorAll(s.sel)) all.push(e);
  window.__upl = all[s.nth] || null; return window.__upl; })(%s)"""


def cmd_upload(args):
    t, ws = pick(args)
    spec = {'sel': args.sel, 'nth': args.nth or 0}
    obj = ws.eval(UPLOAD_FIND_JS % json.dumps(spec), by_value=False)
    if not obj or obj.get('subtype') == 'null' or 'objectId' not in obj:
        raise RuntimeError('no element matches %r (searched the page, same-origin iframes and open shadow roots)' % args.sel)
    if not os.path.isfile(args.file):
        raise RuntimeError('file not found: ' + args.file)
    ws.call('DOM.setFileInputFiles', {'files': [args.file], 'objectId': obj['objectId']})
    n = ws.eval("(() => { const e = window.__upl; return e && e.files ? e.files.length : -1; })()")
    print('attached %s (input now holds %s file(s))' % (os.path.basename(args.file), n))
    metrics.log('upload', n not in (0, -1), host=ws.eval('location.hostname'), files=n)
    state(ws)


OPTIONS_JS = """((alts) => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const roots = [document];
  (function add(r, d){ for (const e of r.querySelectorAll('*')) {
      if (e.shadowRoot) { roots.push(e.shadowRoot); add(e.shadowRoot, d); }
      if ((e.tagName === 'IFRAME' || e.tagName === 'FRAME') && d < 4) { try { const cd = e.contentDocument; if (cd && cd.documentElement) { roots.push(cd); add(cd, d + 1); } } catch (x) {} } } })(document, 0);
  const trig = window.__act;
  const SEL = '[role=option],[role=menuitem],[role=treeitem],[data-automation-id=promptOption],[data-automation-id=menuItem],[role=listbox] li,[role=menu] li,ul[class*=listbox] li,ul[class*=dropdown] li,ul[class*=select] li,li[class*=option],div[class*=option]';
  const seen = new Set(), opts = [];
  for (const r of roots) for (const e of r.querySelectorAll(SEL)) {
    if (seen.has(e) || (trig && (e === trig || trig.contains(e)))) continue;
    seen.add(e);
    const b = e.getBoundingClientRect(); const cs = e.ownerDocument.defaultView.getComputedStyle(e);
    if (b.width <= 0 || b.height <= 0 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    const t = norm(e.innerText || e.getAttribute('aria-label')); if (!t || t.length > 120) continue;
    opts.push([e, t]);
  }
  const texts = opts.map(o => o[1]);
  let hit = null;
  for (const a of alts.map(norm)) {
    hit = opts.find(o => o[1] === a) || opts.find(o => o[1].startsWith(a)) || opts.find(o => o[1].includes(a) && o[1].length < a.length + 30);
    if (hit) break;
  }
  if (!hit) return {n: opts.length, texts: texts.slice(0, 30), hit: null};
  const e = hit[0];
  e.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
  const r = e.getBoundingClientRect();
  let ox = 0, oy = 0, w = e.ownerDocument.defaultView;
  while (w && w.frameElement) { const fr = w.frameElement.getBoundingClientRect(); ox += fr.left + w.frameElement.clientLeft; oy += fr.top + w.frameElement.clientTop; w = w.parent; }
  return {n: opts.length, texts: [], hit: {text: hit[1], x: Math.round(ox + r.left + r.width / 2), y: Math.round(oy + r.top + r.height / 2)}};
})(%s)"""


SHOWN_JS = """(() => { const e = window.__act; if (!e) return '';
  if (e.tagName === 'BUTTON') return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  if (e.value !== undefined && e.value !== '' && e.type !== 'checkbox') return String(e.value).replace(/\\s+/g, ' ').trim().slice(0, 80);
  let c = e;
  for (let i = 0; i < 5 && c; i++, c = c.parentElement) {
    const v = c.querySelector && c.querySelector('[class*=singleValue],[class*=single-value],[class*=multiValue],[class*=multi-value],[data-automation-id=selectedItem]');
    if (v && (v.innerText || '').trim()) return v.innerText.replace(/\\s+/g, ' ').trim().slice(0, 80);
  }
  return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80); })()"""


def shown(ws):
    """The value a person would see in the control (react-select and Workday keep it outside the input)."""
    return ws.eval(SHOWN_JS)


def cmd_dropdown(args):
    """Custom (non-native) dropdown: Workday prompts, Oracle comboboxes, React selects."""
    t, ws = pick(args)
    alts = [a.strip() for a in args.value.split('|') if a.strip()]
    info = find(ws, args)
    before = shown(ws)
    print('dropdown %s %r currently shows %r' % (info['tag'], info['text'] or args.label or args.text or args.sel, before))
    bl = before.lower()
    if before and any(a.lower() in bl or bl in a.lower() for a in alts if len(a) > 1) and bl not in ('select one', 'select'):
        print('already set to %r (matches %s); left unchanged' % (before, alts))
        metrics.log('dropdown', True, how='already_set', label=args.label or '', value=before)
        state(ws)
        return

    def poll(seconds):
        end = time.time() + seconds
        res = None
        while time.time() < end:
            res = ws.eval(OPTIONS_JS % json.dumps(alts))
            if res['hit']:
                return res
            time.sleep(0.4)
        return res

    mouse_click(ws, info['x'], info['y'])
    res = poll(6)
    if not res or not res['hit']:
        # no list or no match: type to filter, then look again, then try Enter
        print('no matching option after opening (saw %d options); typing %r to filter' % (res['n'] if res else 0, alts[0]))
        ws.eval("(() => { const e = window.__act; if (e && e.focus) e.focus(); return 1; })()")
        ws.call('Input.insertText', {'text': alts[0]})
        time.sleep(0.8)
        res = poll(4)
    if res and res['hit']:
        mouse_click(ws, res['hit']['x'], res['hit']['y'])
        time.sleep(0.6)
        print('clicked option %r' % res['hit']['text'])
    else:
        press(ws, 'Enter')
        time.sleep(0.6)
    after = shown(ws)
    print('field now shows %r' % after)
    if after == before or not after or after.lower() in ('select one', 'select'):
        metrics.log('dropdown', False, label=args.label or '', want=alts[0], tag=info['tag'], host=ws.eval('location.hostname'))
        seen = (res or {}).get('texts') or []
        print('ERROR: the field did not change. Options visible: %s' % (seen if seen else 'none (the list never rendered; try cdp_dom.py, then --force on the trigger, then VNC)'))
        sys.exit(1)
    metrics.log('dropdown', True, how='clicked' if res and res.get('hit') else 'enter', label=args.label or '', host=ws.eval('location.hostname'))
    state(ws)


def cmd_shot(args):
    t, ws = pick(args)
    params = {'format': 'png'}
    if args.full:
        params['captureBeyondViewport'] = True
    data = ws.call('Page.captureScreenshot', params)['data']
    path = args.path or '/home/hermes/scratch/shot.png'
    with open(path, 'wb') as f:
        f.write(base64.b64decode(data))
    print('saved %s (%d bytes)' % (path, os.path.getsize(path)))


def cmd_wait(args):
    t, ws = pick(args)
    if args.seconds is not None and not args.text and not args.sel:
        time.sleep(args.seconds)
        state(ws)
        return
    end = time.time() + args.timeout
    while time.time() < end:
        ok = True
        if args.text:
            ok = ok and bool(ws.eval('document.body && document.body.innerText.toLowerCase().includes(%s)' % json.dumps(args.text.lower())))
        if args.sel:
            ok = ok and bool(ws.eval('!!document.querySelector(%s)' % json.dumps(args.sel)))
        if ok:
            print('condition met')
            state(ws)
            return
        time.sleep(0.5)
    print('TIMEOUT after %ss waiting' % args.timeout)
    state(ws)
    sys.exit(3)


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--tab', type=int, default=None)
    target = argparse.ArgumentParser(add_help=False, parents=[common])
    target.add_argument('--sel')
    target.add_argument('--label')
    target.add_argument('--text')
    target.add_argument('--nth', type=int, default=0)
    target.add_argument('--near', help='question text near the control, to pick the right Yes/No among several')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('tabs', parents=[common]).set_defaults(fn=cmd_tabs)
    p = sub.add_parser('new', parents=[common]); p.add_argument('url'); p.set_defaults(fn=cmd_new)
    sub.add_parser('activate', parents=[common]).set_defaults(fn=cmd_activate)
    sub.add_parser('close', parents=[common]).set_defaults(fn=cmd_close)
    p = sub.add_parser('goto', parents=[common]); p.add_argument('url'); p.set_defaults(fn=cmd_goto)
    p = sub.add_parser('click', parents=[target]); p.add_argument('--xy', type=int, nargs=2)
    p.add_argument('--force', action='store_true'); p.set_defaults(fn=cmd_click)
    p = sub.add_parser('href', parents=[target]); p.set_defaults(fn=cmd_href)
    p = sub.add_parser('type', parents=[target])
    p.add_argument('--value'); p.add_argument('--env-file'); p.add_argument('--env-key'); p.add_argument('--clear', action='store_true')
    p.add_argument('--secret', choices=['email', 'password']); p.add_argument('--site')
    p.set_defaults(fn=cmd_type)
    p = sub.add_parser('key', parents=[common]); p.add_argument('name'); p.set_defaults(fn=cmd_key)
    p = sub.add_parser('scroll', parents=[common]); p.add_argument('amount'); p.set_defaults(fn=cmd_scroll)
    p = sub.add_parser('select', parents=[target]); p.add_argument('--value', required=True); p.set_defaults(fn=cmd_select)
    p = sub.add_parser('check', parents=[target]); p.add_argument('--off', action='store_true'); p.set_defaults(fn=cmd_check)
    p = sub.add_parser('upload', parents=[common]); p.add_argument('--sel', required=True); p.add_argument('--file', required=True)
    p.add_argument('--nth', type=int, default=0); p.set_defaults(fn=cmd_upload)
    p = sub.add_parser('dropdown', parents=[target]); p.add_argument('--value', required=True); p.set_defaults(fn=cmd_dropdown)
    p = sub.add_parser('shot', parents=[common]); p.add_argument('path', nargs='?'); p.add_argument('--full', action='store_true'); p.set_defaults(fn=cmd_shot)
    p = sub.add_parser('wait', parents=[common]); p.add_argument('--text'); p.add_argument('--sel')
    p.add_argument('--seconds', type=float); p.add_argument('--timeout', type=float, default=15); p.set_defaults(fn=cmd_wait)
    args = ap.parse_args()
    try:
        args.fn(args)
    except Exception as e:
        print('ERROR: %s' % e)
        sys.exit(1)


if __name__ == '__main__':
    main()
