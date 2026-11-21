#!/usr/bin/env python3
"""Drive the agent Chrome (127.0.0.1:9222) with Playwright attached over CDP (see browser.py).
No VNC and no screen coordinates: elements are found in the DOM of every frame (cross-origin iframes and
open shadow roots included) and clicked with real browser input after Playwright's visible/stable/enabled checks.

Every command acts on the visible tab unless --tab N is given (N = index from `tabs`, or the tab id).

  tabs                                   list tabs (index, id, visible, title, url)
  new URL                                open URL in a new tab
  activate / close                       bring the target tab to the front / close it
  goto URL                               navigate the target tab and wait for it to load
  click  --text "Apply" | --sel CSS | --xy X Y   [--nth N] [--force]   (--force = script click, use when the tool says another element covers the target)
  href   --text "Original Job Post" | --sel CSS                  print the link destination without clicking
  type   --label "Email" | --sel CSS   --value "text"            [--clear]
  type   --label "Password" --secret password [--site HOST] [--clear]   (password chosen per site by creds.py; never printed)
  type   --label "Email" --secret email                              (JOB_EMAIL)
  key    Enter|Tab|Escape|Backspace|Delete|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|PageDown|PageUp|Home|End|Space
  scroll DY | top | bottom               DY in pixels, positive = down
  select --label "Country" | --sel CSS   --value "Canada"        (native <select>: matches option text or value)
  check  --label "I agree" | --sel CSS   [--off] [--near "question text"]   (checkbox / radio)
  upload --sel "input[type=file]" --file /path/to/file [--nth N]
  dropdown --label "Phone Device Type" --list                     read the options first (opens, prints, closes); then pick from them
  dropdown --label "Phone Device Type" --value "Mobile"       custom (non-native) dropdown: opens it, waits for the options, clicks the match.
                                                              --value accepts alternatives: "British Columbia|BC". On failure it prints the options it saw.
  shot   [PATH] [--full]                 save a PNG screenshot (default /home/hermes/scratch/shot.png)
  wait   [--text T] [--sel CSS] [--seconds N] [--timeout 15]

Typed values are never echoed back; the tool reports only lengths and whether '@' arrived.
Browser dialogs (alert/confirm/leave-page) are accepted and reported as a DIALOG line; prompts are dismissed.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser  # noqa: E402  (Playwright over CDP)
import creds  # noqa: E402  per-site passwords; see creds.py
import metrics  # noqa: E402  success/failure event log; see metrics.py
from browser import PWError, short  # noqa: E402

FIND_JS = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'find.js'), encoding='utf-8').read()
KEYS = ['Enter', 'Tab', 'Escape', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
        'PageDown', 'PageUp', 'Home', 'End', 'Space']
CLICK_MS = 4000
BLANK = ('select one', 'select', 'choose', '--', '')
HANDLES = []  # JS handles made by the current command; released when it ends (the daemon lives for hours)


def track(h):
    HANDLES.append(h)
    return h


class Target:
    """The element a command acts on. el = the control (state, value); geo = what to click (a hidden radio's label)."""
    def __init__(self, frame, el, geo, info, count):
        self.frame, self.el, self.geo, self.info, self.count = frame, el, geo, info, count
        self.in_iframe = frame.parent_frame is not None

    def host(self):
        return browser.host_of(self.frame.url)


def resolve(page, args):
    spec = {'sel': args.sel, 'label': args.label, 'text': args.text, 'near': getattr(args, 'near', None)}
    found = []  # (score, in_dialog, frame order, frame, handle, n)
    for i, fr in enumerate(page.frames):
        try:
            h = track(fr.evaluate_handle(FIND_JS, spec))
            meta = h.evaluate('r => r && {score: r.score, in_dialog: r.in_dialog, n: r.items.length}')
        except PWError:
            continue  # detached or still loading
        if meta:
            found.append((meta['score'], not meta['in_dialog'], i, fr, h, meta['n']))
    if any(not f[1] for f in found):
        found = [f for f in found if not f[1]]  # an open popup limits matches to the popup
    if not found:
        raise RuntimeError('no visible element matches %r (try cdp_dom.py to list buttons and fields)' % (args.sel or args.label or args.text))
    best = min(f[0] for f in found)
    group = sorted([f for f in found if f[0] == best], key=lambda f: f[2])
    total = sum(f[5] for f in group)
    k = args.nth or 0
    if k >= total:
        k = 0
    for _, _, _, fr, h, n in group:
        if k < n:
            item = track(h.evaluate_handle('(r, k) => r.items[k]', k))
            return Target(fr, track(item.get_property('el')).as_element(), track(item.get_property('geo')).as_element(),
                          item.evaluate('i => i.info'), total)
        k -= n


# The Workday click_filter (and similar) is a transparent overlay that IS the clickable part of the control.
OVERLAY_JS = """(g) => { g.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const r = g.getBoundingClientRect(); const t = (g.getRootNode().elementFromPoint ? g.getRootNode() : document).elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  if (!t || t === g || g.contains(t) || t.contains(g)) return false;
  const n = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  return t.getAttribute('data-automation-id') === 'click_filter' ||
    (t.parentElement === g.parentElement && n(t.getAttribute('aria-label')) !== '' && n(t.getAttribute('aria-label')) === n(g.innerText || g.getAttribute('aria-label'))); }"""


def real_click(t):
    """Click t.geo with real input. Returns a note. Raises RuntimeError naming the covering element if it is covered."""
    if t.geo.evaluate(OVERLAY_JS):
        t.geo.click(force=True, timeout=CLICK_MS)
        return 'note: a click overlay (for example Workday click_filter) sits on this control; that is normal and the click goes to it'
    try:
        t.geo.click(timeout=CLICK_MS)
        return ''
    except PWError as e:
        s = str(e)
        if 'intercepts pointer events' in s:
            who = next((ln.strip() for ln in s.split('\n') if 'intercepts pointer events' in ln), '')
            raise RuntimeError('another element covers the target (%s). Close the popup or overlay (key Escape), or use --force' % who[:160])
        if 'not enabled' in s or 'disabled' in s:
            raise RuntimeError('the element is disabled; fill the required fields first')
        raise RuntimeError('click failed: %s' % short(e))


def page_of(sess, args):
    return sess.pick(args.tab)


def cmd_tabs(sess, args):
    for i, (t, p) in enumerate(sess.tabs()):
        try:
            vis = p.evaluate('document.visibilityState') if p else 'loading'
        except Exception:
            vis = '?'
        print('%d | %s | %s | %s | %s' % (i, t['id'], vis, t['title'][:60], t['url'][:120]))


def cmd_new(sess, args):
    t = browser.new_tab(args.url)
    print('opened tab id=%s' % t['id'])
    time.sleep(1.5)
    cmd_tabs(sess, args)


def target_of(sess, args):
    """The tab's target without needing Playwright attached to it (works on a tab that is stuck loading)."""
    if args.tab is None:
        return page_of(sess, args)[0]
    ts = browser.targets()
    s = str(args.tab)
    hit = ts[int(s)] if s.isdigit() and int(s) < len(ts) else next((t for t in ts if t['id'] == s), None)
    if hit is None:
        raise RuntimeError('no tab %s (see cdp_act.py tabs)' % s)
    return hit


def cmd_activate(sess, args):
    t = target_of(sess, args)
    browser.http('/json/activate/' + t['id'])
    print('activated %s' % t['id'])


def cmd_close(sess, args):
    t = target_of(sess, args)
    browser.http('/json/close/' + t['id'])
    print('closed %s' % t['id'])


def cmd_goto(sess, args):
    t, p = page_of(sess, args)
    try:
        p.goto(args.url, wait_until='load', timeout=25000)
    except browser.PWTimeout:
        print('note: the page had not finished loading after 25 s')
    print(browser.state_line(p))


def cmd_click(sess, args):
    t, p = page_of(sess, args)
    if args.xy:
        x, y = args.xy
        print('click at viewport %d,%d' % (x, y))
        p.mouse.click(x, y)
    else:
        tg = resolve(p, args)
        print('click %s %r%s (matches=%d)' % (tg.info['tag'], tg.info['text'], ' [in iframe %s]' % tg.host() if tg.in_iframe else '', tg.count))
        if tg.info['disabled']:
            print('WARNING: element is disabled')
        if args.force:
            tg.el.evaluate('e => e.click()')
            print('forced element.click() (script click, not a real mouse event)')
        else:
            note = real_click(tg)
            if note:
                print(note)
    time.sleep(0.8)
    print(browser.state_line(p))


def cmd_href(sess, args):
    t, p = page_of(sess, args)
    tg = resolve(p, args)
    h = tg.el.evaluate("e => { const a = e.closest ? e.closest('a') : null;"
                       " return {href: (a && a.href) || e.href || '', target: (a && a.target) || e.target || ''}; }")
    if not h['href']:
        raise RuntimeError('matched %s %r has no link href' % (tg.info['tag'], tg.info['text']))
    print('href: %s (target=%s)' % (h['href'], h['target'] or 'same tab'))


FOCUS_JS = """(e) => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
  if (a && a.tagName === 'IFRAME') return 'iframe';
  return (a === e || e.contains(a) || (a && a.contains(e))) ? 'ok' : (a ? a.tagName + ' ' + (a.getAttribute('aria-label') || a.placeholder || a.name || a.className || '').toString().slice(0, 50) : 'none'); }"""


def cmd_type(sess, args):
    t, p = page_of(sess, args)
    tg = resolve(p, args)
    note = ''
    if args.secret:
        host = args.site or tg.host() or browser.expr(p, 'location.hostname') or ''
        value, label = creds.resolve(args.secret, host)
        note = '; %s taken from %s (host %r)' % (args.secret, label, host)
    elif args.value is not None:
        value = args.value
    else:
        raise RuntimeError('give --value or --secret')
    print('field %s type=%s%s' % (tg.info['tag'], tg.info['type'], ' [in iframe %s]' % tg.host() if tg.in_iframe else ''))
    try:
        real_click(tg)
    except RuntimeError as e:
        print('note: %s; focusing it directly' % e)
    tg.el.evaluate('e => e.focus()')
    if args.clear:
        tg.el.evaluate("e => { if (e.select) e.select(); else document.execCommand('selectAll'); }")
        p.keyboard.press('Delete')
    if value:
        foc = tg.el.evaluate(FOCUS_JS)
        if foc not in ('ok', 'iframe'):
            metrics.log('type', False, why='focus_elsewhere', focus=foc, label=args.label or '')
            raise RuntimeError('focus is on a different element (%s), not the target; nothing typed. An open dropdown or popup is probably stealing focus: press Escape (cdp_act.py key Escape), click the target again, or for an address/city autocomplete type then pick the suggestion' % foc)
        p.keyboard.insert_text(value)
    o = tg.el.evaluate("e => { const v = (e.value !== undefined ? e.value : e.innerText) || ''; return {len: v.length, at: v.includes('@')}; }")
    print('typed %d chars; field now holds %d chars%s%s' % (len(value), o['len'], '; contains @' if o['at'] else '', note))
    print(browser.state_line(p))


def cmd_key(sess, args):
    t, p = page_of(sess, args)
    if args.name not in KEYS:
        raise RuntimeError('unknown key %r; choose from %s' % (args.name, ', '.join(KEYS)))
    p.keyboard.press(' ' if args.name == 'Space' else args.name)
    time.sleep(0.4)
    print(browser.state_line(p))


def cmd_scroll(sess, args):
    t, p = page_of(sess, args)
    if args.amount == 'top':
        p.evaluate('() => window.scrollTo(0, 0)')
    elif args.amount == 'bottom':
        p.evaluate('() => window.scrollTo(0, document.documentElement.scrollHeight)')
    else:
        w, h = p.evaluate('() => [innerWidth, innerHeight]')
        p.mouse.move(w / 2, h / 2)
        p.mouse.wheel(0, float(args.amount))
    time.sleep(0.5)
    print(browser.state_line(p))


def cmd_select(sess, args):
    t, p = page_of(sess, args)
    tg = resolve(p, args)
    if tg.info['tag'] != 'select':
        raise RuntimeError('not a native <select> (it is %s); use dropdown instead' % tg.info['tag'])
    r = tg.el.evaluate("""(e, want) => { const w = want.trim().toLowerCase();
      const opt = [...e.options].find(o => o.text.trim().toLowerCase() === w || o.value.toLowerCase() === w)
               || [...e.options].find(o => o.text.trim().toLowerCase().includes(w));
      return opt ? {ok: true, value: opt.value, chosen: opt.text.trim()} : {ok: false, options: [...e.options].map(o => o.text.trim()).slice(0, 25)}; }""", args.value)
    if not r['ok']:
        raise RuntimeError('no option matches %r; options: %s' % (args.value, r['options']))
    tg.el.select_option(value=r['value'], timeout=CLICK_MS)
    print('selected %r' % r['chosen'])
    print(browser.state_line(p))


CHECKED_JS = """(e) => {
  if (typeof e.checked === 'boolean' && /^(radio|checkbox)$/.test(e.type || '')) return e.checked;
  let c = e; for (let i = 0; i < 4 && c; i++, c = c.parentElement) { const a = c.getAttribute && c.getAttribute('aria-checked'); if (a) return a === 'true'; }
  return null; }"""


def cmd_check(sess, args):
    """Tick/untick a checkbox or pick a radio, then VERIFY the page's state; falls back from a real click to the label to element.click()."""
    t, p = page_of(sess, args)
    tg = resolve(p, args)
    want = not args.off
    host = tg.host()
    now = tg.el.evaluate(CHECKED_JS)
    if now == want:
        print('already %s' % ('checked' if want else 'unchecked'))
        metrics.log('check', True, how='already', host=host)
        print(browser.state_line(p))
        return

    def real():
        real_click(tg)

    steps = [
        ('real click', real),
        ('label click', lambda: tg.el.evaluate("e => { const l = e.labels && e.labels[0] || e.closest('label'); if (l) l.click(); }")),
        ('element.click()', lambda: tg.el.evaluate('e => e.click()')),
        ('set checked + events', lambda: tg.el.evaluate("(e, w) => { e.checked = w; for (const n of ['input', 'change', 'click']) e.dispatchEvent(new Event(n, {bubbles: true})); }", want)),
    ]
    how = ''
    for how, fn in steps:
        try:
            fn()
        except RuntimeError as e:
            print('note: %s failed: %s' % (how, e))
        time.sleep(0.4)
        now = tg.el.evaluate(CHECKED_JS)
        if now is None or now == want:
            break
    if now is None:
        print('clicked (%s); this control exposes no checked state, so confirm with a screenshot' % how)
        metrics.log('check', True, how=how + ' unverified', host=host)
    elif now == want:
        print('now %s (via %s)' % ('checked' if want else 'unchecked', how))
        metrics.log('check', True, how=how, host=host)
    else:
        metrics.log('check', False, why='state did not change after 4 methods', host=host)
        print('ERROR: still %s after a real click, label click, element.click() and setting it directly. Take a screenshot to see what the page shows, and read any validation message; if the page shows the right choice, move on.' % ('checked' if now else 'unchecked'))
        sys.exit(1)
    print(browser.state_line(p))


def cmd_upload(sess, args):
    t, p = page_of(sess, args)
    if not os.path.isfile(args.file):
        raise RuntimeError('file not found: ' + args.file)
    k = args.nth or 0
    hit = None
    for fr in p.frames:
        try:
            loc = fr.locator(args.sel)
            n = loc.count()
        except PWError:
            continue
        if k < n:
            hit = (fr, loc.nth(k))
            break
        k -= n
    if not hit:
        raise RuntimeError('no element matches %r (searched every frame and open shadow root)' % args.sel)
    fr, loc = hit
    loc.set_input_files(args.file, timeout=10000)
    n = loc.evaluate('e => e.files ? e.files.length : -1')
    print('attached %s (input now holds %s file(s))%s' % (os.path.basename(args.file), n, ' [in iframe %s]' % browser.host_of(fr.url) if fr.parent_frame else ''))
    metrics.log('upload', n not in (0, -1), host=browser.host_of(fr.url), files=n)
    print(browser.state_line(p))


OPTIONS_JS = """(alts) => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  const roots = [document];
  (function add(r) { for (const e of r.querySelectorAll('*')) if (e.shadowRoot) { roots.push(e.shadowRoot); add(e.shadowRoot); } })(document);
  const trig = window.__cdpTrigger;
  const SEL = '[role=option],[role=menuitem],[role=treeitem],[data-automation-id=promptOption],[data-automation-id=menuItem],[role=listbox] li,[role=menu] li,ul[class*=listbox] li,ul[class*=dropdown] li,ul[class*=select] li,li[class*=option],div[class*=option]';
  const seen = new Set(), opts = [];
  for (const r of roots) for (const e of r.querySelectorAll(SEL)) {
    if (seen.has(e) || (trig && (e === trig || trig.contains(e)))) continue;
    seen.add(e);
    const b = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    if (b.width <= 0 || b.height <= 0 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    const t = norm(e.innerText || e.getAttribute('aria-label')); if (!t || t.length > 120) continue;
    opts.push([e, t]);
  }
  let hit = null;
  for (const a of alts.map(norm)) {
    hit = opts.find(o => o[1] === a) || opts.find(o => o[1].startsWith(a)) || opts.find(o => o[1].includes(a) && o[1].length < a.length + 30);
    if (hit) break;
  }
  return {n: opts.length, texts: opts.map(o => o[1]).slice(0, 30), text: hit ? hit[1] : null, el: hit ? hit[0] : null};
}"""

SHOWN_JS = """(e) => {
  if (e.tagName === 'BUTTON') return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  if (e.value !== undefined && e.value !== '' && e.type !== 'checkbox') return String(e.value).replace(/\\s+/g, ' ').trim().slice(0, 80);
  let c = e;
  for (let i = 0; i < 5 && c; i++, c = c.parentElement) {
    const v = c.querySelector && c.querySelector('[class*=singleValue],[class*=single-value],[class*=multiValue],[class*=multi-value],[data-automation-id=selectedItem]');
    if (v && (v.innerText || '').trim()) return v.innerText.replace(/\\s+/g, ' ').trim().slice(0, 80);
  }
  return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80); }"""


def shown(tg, page, args):
    """The value a person would see in the control (react-select and Workday keep it outside the input)."""
    try:
        return tg.el.evaluate(SHOWN_JS)
    except PWError:  # the trigger was re-rendered: find it again
        return resolve(page, args).el.evaluate(SHOWN_JS)


def find_option(page, alts):
    """Look for a visible option matching alts in every frame. Returns (handle or None, text, n, texts)."""
    n, texts = 0, []
    for fr in page.frames:
        try:
            h = track(fr.evaluate_handle(OPTIONS_JS, alts))
            meta = h.evaluate('r => ({n: r.n, texts: r.texts, text: r.text})')
        except PWError:
            continue
        n += meta['n']
        texts += meta['texts']
        if meta['text']:
            return track(h.get_property('el')).as_element(), meta['text'], n, texts
    return None, None, n, texts[:30]


def cmd_dropdown(sess, args):
    """Custom (non-native) dropdown: Workday prompts, Oracle comboboxes, React selects."""
    t, p = page_of(sess, args)
    if not args.value and not args.list:
        raise RuntimeError('give --value, or --list to only read the options')
    alts = [a.strip() for a in (args.value or '').split('|') if a.strip()]
    tg = resolve(p, args)
    before = shown(tg, p, args)
    print('dropdown %s %r currently shows %r' % (tg.info['tag'], tg.info['text'] or args.label or args.text or args.sel, before))
    bl = before.lower()
    if not args.list and before and any(a.lower() in bl or bl in a.lower() for a in alts if len(a) > 1) and bl not in BLANK:
        print('already set to %r (matches %s); left unchanged' % (before, alts))
        metrics.log('dropdown', True, how='already_set', label=args.label or '', value=before)
        print(browser.state_line(p))
        return
    tg.el.evaluate('e => { window.__cdpTrigger = e; }')

    def poll(seconds):
        end = time.time() + seconds
        res = (None, None, 0, [])
        while time.time() < end:
            res = find_option(p, alts)
            if res[0]:
                break
            time.sleep(0.4)
        return res

    try:
        real_click(tg)
    except RuntimeError as e:
        print('note: %s; trying a script click' % e)
        tg.el.evaluate('e => e.click()')
    if args.list:
        # read-only: show what the list offers so the answer can be chosen from real options, not guessed
        time.sleep(1.5)
        _, _, n, texts = find_option(p, ['\x00'])
        print('options (%d): %s' % (n, texts if texts else 'none rendered (an async list may need typed text: type a few letters, then run dropdown --list again)'))
        p.keyboard.press('Escape')
        print(browser.state_line(p))
        return
    opt, text, n, texts = poll(6)
    if texts:
        print('options offered: %s' % texts)
    if not opt:
        # no list or no match: type to filter, then look again, then try Enter
        print('no matching option after opening (saw %d options); typing %r to filter' % (n, alts[0]))
        tg.el.evaluate('e => e.focus && e.focus()')
        p.keyboard.insert_text(alts[0])
        time.sleep(0.8)
        opt, text, n, texts2 = poll(4)
        texts = texts2 or texts
    if opt:
        try:
            opt.click(timeout=CLICK_MS)
        except PWError:
            opt.click(force=True, timeout=CLICK_MS)
        time.sleep(0.6)
        print('clicked option %r' % text)
    else:
        p.keyboard.press('Enter')
        time.sleep(0.6)
    after = shown(tg, p, args)
    print('field now shows %r' % after)
    # Picking the value the control already showed (a flag + dial code that reads "+1" for Canada) is a success when an option was clicked.
    if after.lower() in BLANK or (after == before and not opt):
        metrics.log('dropdown', False, label=args.label or '', want=alts[0], tag=tg.info['tag'], host=tg.host())
        print('ERROR: the field did not change. Options visible: %s' % (texts if texts else 'none (the list never rendered; try cdp_dom.py, then --force on the trigger, then VNC)'))
        sys.exit(1)
    metrics.log('dropdown', True, how='clicked' if opt else 'enter', label=args.label or '', host=tg.host())
    print(browser.state_line(p))


def cmd_shot(sess, args):
    t, p = page_of(sess, args)
    path = args.path or '/home/hermes/scratch/shot.png'
    p.screenshot(path=path, full_page=bool(args.full), timeout=20000)
    print('saved %s (%d bytes)' % (path, os.path.getsize(path)))


def cmd_wait(sess, args):
    t, p = page_of(sess, args)
    if args.seconds is not None and not args.text and not args.sel:
        time.sleep(args.seconds)
        print(browser.state_line(p))
        return
    end = time.time() + args.timeout
    while time.time() < end:
        ok = True
        if args.text:
            ok = any(_frame_has_text(fr, args.text.lower()) for fr in p.frames)
        if ok and args.sel:
            ok = any(_frame_count(fr, args.sel) for fr in p.frames)
        if ok:
            print('condition met')
            print(browser.state_line(p))
            return
        time.sleep(0.5)
    print('TIMEOUT after %ss waiting' % args.timeout)
    print(browser.state_line(p))
    sys.exit(3)


def _frame_has_text(fr, text):
    try:
        return bool(fr.evaluate('t => !!document.body && document.body.innerText.toLowerCase().includes(t)', text))
    except PWError:
        return False


def _frame_count(fr, sel):
    try:
        return fr.locator(sel).count() > 0
    except PWError:
        return False


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--tab', default=None, help='tab index from `tabs`, or a tab id')
    target = argparse.ArgumentParser(add_help=False, parents=[common])
    target.add_argument('--sel')
    target.add_argument('--label')
    target.add_argument('--text')
    target.add_argument('--nth', type=int, default=0)
    target.add_argument('--near', help='question text near the control, to pick the right Yes/No among several')
    ap = argparse.ArgumentParser(prog='cdp_act.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
    p.add_argument('--value'); p.add_argument('--clear', action='store_true')
    p.add_argument('--secret', choices=['email', 'password']); p.add_argument('--site')
    p.set_defaults(fn=cmd_type)
    p = sub.add_parser('key', parents=[common]); p.add_argument('name'); p.set_defaults(fn=cmd_key)
    p = sub.add_parser('scroll', parents=[common]); p.add_argument('amount'); p.set_defaults(fn=cmd_scroll)
    p = sub.add_parser('select', parents=[target]); p.add_argument('--value', required=True); p.set_defaults(fn=cmd_select)
    p = sub.add_parser('check', parents=[target]); p.add_argument('--off', action='store_true'); p.set_defaults(fn=cmd_check)
    p = sub.add_parser('upload', parents=[common]); p.add_argument('--sel', required=True); p.add_argument('--file', required=True)
    p.add_argument('--nth', type=int, default=0); p.set_defaults(fn=cmd_upload)
    p = sub.add_parser('dropdown', parents=[target]); p.add_argument('--value'); p.add_argument('--list', action='store_true', help='only open the list and print its options'); p.set_defaults(fn=cmd_dropdown)
    p = sub.add_parser('shot', parents=[common]); p.add_argument('path', nargs='?'); p.add_argument('--full', action='store_true'); p.set_defaults(fn=cmd_shot)
    p = sub.add_parser('wait', parents=[common]); p.add_argument('--text'); p.add_argument('--sel')
    p.add_argument('--seconds', type=float); p.add_argument('--timeout', type=float, default=15); p.set_defaults(fn=cmd_wait)
    return ap


def run(sess, argv):
    """Run one command in an attached session (called by the browser daemon). Returns the exit code."""
    args = parser().parse_args(argv)
    try:
        args.fn(sess, args)
    except PWError as e:
        print('ERROR: %s' % short(e))
        return 1
    except RuntimeError as e:
        print('ERROR: %s' % e)
        return 1
    finally:
        while HANDLES:
            try:
                HANDLES.pop().dispose()
            except Exception:
                pass
    return 0


def http_fallback(argv):
    """`tabs` and `close` without Playwright, for when attaching to Chrome is stalled by a stuck tab."""
    args = parser().parse_args(argv)
    ts = browser.targets()
    if args.cmd == 'tabs':
        for i, t in enumerate(ts):
            print('%d | %s | ? | %s | %s' % (i, t['id'], t['title'][:60], t['url'][:120]))
        return 0
    s = '' if args.tab is None else str(args.tab)
    hit = ts[int(s)] if s.isdigit() and int(s) < len(ts) else next((t for t in ts if t['id'] == s), None)
    if hit is None:
        print('ERROR: give --tab N or a tab id (the visible tab is unknown without an attached session)')
        return 1
    browser.http('/json/close/' + hit['id'])
    print('closed %s' % hit['id'])
    return 0


def main():
    argv = sys.argv[1:]
    for i, a in enumerate(argv[:-1]):  # the daemon runs elsewhere: hand it absolute paths
        if a == '--file':
            argv[i + 1] = os.path.abspath(argv[i + 1])
    if len(argv) >= 2 and argv[0] == 'shot' and not argv[1].startswith('-'):
        argv[1] = os.path.abspath(argv[1])
    code, out = browser.dispatch('cdp_act', argv)
    if code == 1 and argv[:1] in (['tabs'], ['close']) and 'did not answer' in out:
        sys.stdout.write(out.replace('ERROR: ', 'note: ', 1))
        code = http_fallback(argv)
    else:
        sys.stdout.write(out)
    sys.exit(code)


if __name__ == '__main__':
    main()
