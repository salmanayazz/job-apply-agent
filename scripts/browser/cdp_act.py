#!/usr/bin/env python3
"""Drive the agent browser (the patched Firefox that browser.py's daemon runs; Playwright API).
Elements are found in the DOM of every frame (cross-origin iframes and open shadow roots included) and clicked with
real browser input after Playwright's visible/stable/enabled checks. Coordinates (`click --xy`, `look`, `at`) are
viewport CSS pixels, input goes through the browser itself (no desktop tools).

Every command acts on the active tab unless --tab N is given (N = index from `tabs`, or the tab id). The active
tab is the newest one (including a tab a page opened) or the one last activated.

  tabs                                   list tabs (index, id, active, title, url)
  new URL                                open URL in a new tab
  activate / close                       bring the target tab to the front / close it
  goto URL                               navigate the target tab and wait for it to load
  reload                                 reload the target tab (a page that stopped responding); typed values are lost
  Every command that takes a target (click, href, type, select, check, dropdown, upload) accepts --ref eN (or
  --ref fK:eN for an element in iframe K): the ref printed by cdp_dom.py --refs. It names exactly one element, so use it
  in preference to --label/--text/--nth. A ref the page no longer has prints "ref ... is gone" and exits 2: run
  cdp_dom.py again. --label/--text/--sel/--near still work.
  click  --ref eN | --text "Apply" | --sel CSS | --xy X Y   [--nth N] [--force] [--deny REGEX]   (--force = script click, use when
         the tool says another element covers the target; --deny refuses, exit 3, a target whose text matches, and with
         --xy also a point inside a frame)
  href   --text "Original Job Post" | --sel CSS                  print the link destination without clicking
  type   --ref eN | --label "Email" | --sel CSS   --value "text"   [--clear]   (--clear --value "" empties the field)
         dates in Month/Day/Year boxes: --value with the whole date's digits (052028), filled box by box and checked;
         a native date input takes YYYY-MM-DD
  type   --label "Password" --secret password [--site HOST] [--clear]   (password chosen per site by creds.py; never printed)
  type   --label "Email" --secret email                              (JOB_EMAIL)
  key    Enter|Tab|Escape|Backspace|Delete|ArrowUp|ArrowDown|ArrowLeft|ArrowRight|PageDown|PageUp|Home|End|Space
  scroll DY | top | bottom               DY in pixels, positive = down
  select --ref eN | --label "Country" | --sel CSS   --value "Canada"        (native <select>: matches option text or value)
  check  --ref eN | --label "I agree" | --sel CSS   [--off] [--near "question text"]   (checkbox / radio)
  upload --ref eN | --sel "input[type=file]"   --file /path/to/file [--nth N]
  dropdown --label "Phone Device Type" --list                     read the options first (opens, prints, closes); then pick from them
  dropdown --ref eN --list [--json]                               same, but the list stays open and each option is printed with a ref
                                                                  (--json: one line {n, options: [{ref, text}], left_open}):
                                                                  pick one with `click --ref <option ref>` (key Escape closes the list)
  dropdown --label "Phone Device Type" --value "Mobile"       custom (non-native) dropdown: opens it, waits for the options, clicks the match.
                                                              --value accepts alternatives: "British Columbia|BC". On failure it prints the options it saw.
  cookies --clear DOMAIN                 delete that site's cookies (fixes a redirect loop from stale sign-in state)
  shot   [PATH] [--full]                 save a PNG screenshot (default <scratch>/shot.png)
  look   [PATH]                          viewport screenshot in CSS pixels (the pixels `click --xy` takes); prints JSON
                                         {path, url, x, y (scroll), w, h, dpr, tab}
  at     --xy X Y                        what is at that viewport point (tag, type, role, text, frame, href) as JSON
  focus                                  the focused element (tag, type, label, editable) as JSON
  type-text --value V                    type at the focused element with the keyboard (no ref needed)
  has-link URL                           exit 0 when a frame of the page links to exactly URL, else 1
  wait   [--text T] [--sel CSS] [--seconds N] [--timeout 15]
  jobright-check                         on a Jobright listing tab: prints APPLY_BUTTON (not applied yet) or NO_APPLY_BUTTON (Jobright already counts it as applied)
  jobright-applied                       after an APPLIED record: on the Jobright listing tab, press "Apply with autofill" (which opens
                                         Jobright's "have you applied?" popup), answer Yes, close the tab that press opened

Repeat guard: the 3rd identical click/type/check/select/dropdown/upload/key in a row that changed nothing on the page
still runs, but prints a WARNING: inspect again and pick another control or approach.
Typed values are never echoed back; the tool reports only lengths and whether '@' arrived.
Browser dialogs (alert/confirm/leave-page) are accepted and reported as a DIALOG line; prompts are dismissed.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import browser  # noqa: E402  (the browser daemon; see browser.py)
import creds  # noqa: E402  per-site passwords; see creds.py
import smooth_scroll  # noqa: E402  wheel scrolling instead of jumps; see smooth_scroll.py
import metrics  # noqa: E402  success/failure event log; see metrics.py
import answers  # noqa: E402  what was answered, for review after the fact; see answers.py
from browser import short  # noqa: E402
from answers import norm, same_answer  # noqa: E402  (shared with scripts/agent/form.py)

FIND_JS = open(config.script('find.js'), encoding='utf-8').read()
# the shared ref function (ref.js, without its comment lines), pasted into OPTIONS_JS
REF_JS = ''.join(l for l in open(config.script('ref.js'), encoding='utf-8').read().splitlines(True) if not l.startswith('//')).strip()
KEYS = ['Enter', 'Tab', 'Escape', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
        'PageDown', 'PageUp', 'Home', 'End', 'Space'] + list('0123456789')
CLICK_MS = 4000
BLANK = ('select one', 'select', 'choose', '--', '')
HANDLES = []  # JS handles made by the current command; released when it ends (the daemon lives for hours)


def record(cmd, tg, args, value, shown=None, ok=True):
    """Note an answer in the listing's answers file (answers.py). Values under secret-looking labels are not kept."""
    label = (args.label or args.text or args.sel or (tg.info.get('text') if tg else '') or '')
    answers.log('set', cmd=cmd, label=label[:120], question=(getattr(args, 'near', None) or '')[:160],
                value=answers.masked(label, value), shown=None if shown is None else answers.masked(label, shown),
                ok=ok, host=tg.host() if tg else '', nth=args.nth or None)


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


class RefGone(RuntimeError):
    """A --ref that matches nothing visible: the page changed since the last cdp_dom.py."""
    def __init__(self, ref):
        super().__init__(ref)
        self.ref = ref


REF = re.compile(r'^(?:f(\d+):)?(e\d+)$')


def ref_scope(page, ref, everywhere=False):
    """(CSS selector, [(frame index, frame)]) for a --ref: eN is in the top frame, fK:eN in frame K of page.frames.
    everywhere: every frame (the frames are numbered again when the page changes, so frame K may no longer hold it)."""
    m = REF.match(ref.strip())
    if not m:
        raise RuntimeError('bad --ref %r: use the ref cdp_dom.py --refs printed, like e14 or f2:e14' % ref)
    k = int(m.group(1) or 0)
    frames = list(enumerate(page.frames))
    return '[data-agent-ref="%s"]' % m.group(2), frames if everywhere else [f for f in frames if f[0] == k]


REF_LABEL_JS = r"""e => { const n = s => (s || '').replace(/\s+/g, ' ').trim();
  const t = n(e.labels && e.labels[0] ? e.labels[0].innerText : '') || n(e.getAttribute('aria-label')) || n(e.placeholder) || n(e.innerText) || n(e.name);
  const g = e.closest('fieldset,[role=radiogroup],[role=group]');
  const lg = g && (g.querySelector('legend') ? n(g.querySelector('legend').innerText) : n(g.getAttribute('aria-label')));
  return ((lg ? lg + ': ' : '') + t).slice(0, 120); }"""


def resolve(page, args):
    ref = getattr(args, 'ref', None)
    spec = {'sel': args.sel, 'label': args.label, 'text': args.text, 'near': getattr(args, 'near', None)}
    frames = list(enumerate(page.frames))
    if ref:  # the ref names one element: no label, text or --near matching
        spec = {'sel': None, 'label': None, 'text': None, 'near': None}
        spec['sel'], frames = ref_scope(page, ref)
    found = []  # (score, in_dialog, frame order, frame, handle, n)
    for scope in ([frames, ref_scope(page, ref, True)[1]] if ref else [frames]):  # a ref: its frame, else any frame
        for i, fr in scope:
            try:
                h = track(fr.evaluate_handle(FIND_JS, spec))
                meta = h.evaluate('r => r && {score: r.score, in_dialog: r.in_dialog, n: r.items.length}')
            except browser.PWError:
                continue  # detached or still loading
            if meta:
                found.append((meta['score'], not meta['in_dialog'], i, fr, h, meta['n']))
        if found:
            break
    if any(not f[1] for f in found):
        found = [f for f in found if not f[1]]  # an open popup limits matches to the popup
    if not found:
        if ref:
            raise RefGone(ref)
        near = getattr(args, 'near', None)
        raise RuntimeError('no visible element matches %r%s (try cdp_dom.py to list buttons and fields)' % (
            args.sel or args.label or args.text or near, ' near %r' % near if near and (args.sel or args.label or args.text) else ''))
    best = min(f[0] for f in found)
    group = sorted([f for f in found if f[0] == best], key=lambda f: f[2])
    total = sum(f[5] for f in group)
    k = args.nth or 0
    if k >= total:
        raise RuntimeError('--nth %d is out of range: only %d element(s) match %r (count from 0)' % (k, total, args.sel or args.label or args.text or getattr(args, 'near', None)))
    k0 = k
    for _, _, _, fr, h, n in group:
        if k < n:
            # get_property, not evaluate_handle: invisible_playwright implements no evaluate_handle on a handle
            item = track(track(h.get_property('items')).get_property(str(k)))
            info = item.evaluate('i => i.info')
            if ref and not args.label:  # the answers file keys on a label: name the question for a ref
                try:
                    args.label = track(item.get_property('el')).as_element().evaluate(REF_LABEL_JS)
                except browser.PWError:
                    pass
            if total > 1 and args.cmd != 'click':
                print('note: %d elements match; using #%d%s (--nth N picks another)' % (
                    total, k0, '' if not info.get('covered') else ', which another element covers'))
            return Target(fr, track(item.get_property('el')).as_element(), track(item.get_property('geo')).as_element(),
                          info, total)
        k -= n


# The Workday click_filter (and similar) is a transparent overlay that IS the clickable part of the control.
OVERLAY_JS = """(g) => {
  const r = g.getBoundingClientRect(); const t = (g.getRootNode().elementFromPoint ? g.getRootNode() : document).elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  if (!t || t === g || g.contains(t) || t.contains(g)) return false;
  const n = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  return t.getAttribute('data-automation-id') === 'click_filter' ||
    (t.parentElement === g.parentElement && n(t.getAttribute('aria-label')) !== '' && n(t.getAttribute('aria-label')) === n(g.innerText || g.getAttribute('aria-label'))); }"""


# What a real click at the element's centre would hit, if that is not the element itself (null = the element, one of
# its descendants, a shadow host it lives in, or the label that belongs to it). invisible_playwright's click does not
# check this, so without it a click on a covered element lands on whatever covers it.
COVER_JS = r"""e => {
  const r = e.getBoundingClientRect();
  if (!r.width || !r.height) return null;
  const x = r.left + r.width / 2, y = r.top + r.height / 2;
  let h = document.elementFromPoint(x, y);
  while (h && h.shadowRoot) { const d = h.shadowRoot.elementFromPoint(x, y); if (!d || d === h) break; h = d; }
  if (!h) return null;
  if (h === e || e.contains(h)) return null;
  for (let n = e; n; n = n.getRootNode().host || null) if (n === h) return null;
  const lab = h.closest && h.closest('label');
  if (lab && (lab.control === e || lab.contains(e))) return null;
  const cls = typeof h.className === 'string' && h.className.trim() ? '.' + h.className.trim().split(/\s+/).slice(0, 2).join('.') : '';
  const txt = (h.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 40);
  return (h.tagName.toLowerCase() + (h.id ? '#' + h.id : '') + cls + (txt ? ' "' + txt + '"' : '')).slice(0, 160);
}"""


def real_click(t):
    """Click t.geo with real input. Returns a note. Raises RuntimeError naming the covering element if it is covered."""
    smooth_scroll.bring_into_view(t.geo)
    if t.geo.evaluate(OVERLAY_JS):
        t.geo.click(force=True, timeout=CLICK_MS)
        return 'note: a click overlay (for example Workday click_filter) sits on this control; that is normal and the click goes to it'
    end = time.time() + 2  # a cover that is fading out or an animation that is ending gets a moment, as Playwright gave it
    who = t.geo.evaluate(COVER_JS)
    while who and time.time() < end:
        time.sleep(0.25)
        who = t.geo.evaluate(COVER_JS)
    if who:
        raise RuntimeError('another element covers the target (%s intercepts pointer events). Close the popup or overlay (key Escape), or use --force' % who)
    try:
        t.geo.click(timeout=CLICK_MS)
        return ''
    except browser.PWError as e:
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
        print('%d | %s | %s | %s | %s' % (i, t['id'], 'active' if t['active'] else '-', t['title'][:60], t['url'][:120]))


def cmd_new(sess, args):
    p = sess.new_tab(args.url)
    print('opened tab id=%s' % sess.tab_id(p))
    cmd_tabs(sess, args)


def cmd_activate(sess, args):
    t, p = page_of(sess, args)
    sess.activate(p)
    print('activated %s' % t['id'])


def cmd_close(sess, args):
    t, p = page_of(sess, args)
    sess.close_tab(p)
    print('closed %s' % t['id'])


def cmd_goto(sess, args):
    t, p = page_of(sess, args)
    try:
        p.goto(args.url, wait_until='load', timeout=25000)
    except browser.PWTimeout:
        print('note: the page had not finished loading after 25 s')
    print(browser.state_line(p))


def cmd_reload(sess, args):
    """Reload the tab: the way out of a page that stopped responding (a hung add-on, a stuck spinner)."""
    t, p = page_of(sess, args)
    try:
        # A fresh load of the same URL: Firefox's own reload restores typed form values, so the page would not come
        # back clean. A URL with a #fragment would only scroll on goto, so that one uses reload.
        if '#' in p.url:
            p.reload(wait_until='load', timeout=25000)
        else:
            p.goto(p.url, wait_until='load', timeout=25000)
    except browser.PWTimeout:
        print('note: the page had not finished loading after 25 s')
    print('reloaded; anything typed on this page before is gone')
    print(browser.state_line(p))


def cmd_click(sess, args):
    t, p = page_of(sess, args)
    deny = re.compile(args.deny, re.I) if getattr(args, 'deny', None) else None
    if args.xy:
        x, y = args.xy
        if deny:
            at = p.evaluate(AT_JS, [x, y])
            if at.get('frame') or deny.search(at.get('text') or ''):
                print('REFUSED: the point %d,%d is on %s %r, which this agent may not click' % (x, y, at.get('tag'), at.get('text') or at.get('frame')))
                return 3
        print('click at viewport %d,%d' % (x, y))
        p.mouse.click(x, y)
    else:
        tg = resolve(p, args)
        if deny and deny.search(tg.info.get('text') or ''):
            print('REFUSED: %s %r is a control this agent may not click' % (tg.info['tag'], tg.info['text']))
            return 3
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


# Segmented date inputs (separate Month / Day / Year boxes, as Workday draws them): the widget moves focus itself
# (to the first empty box, and on to the next box once one is full), and it reacts to key presses, not inserted text.
DATE_JS = r"""(e) => {
  const kind = x => { if (x.getAttribute('role') === 'combobox' || x.getAttribute('aria-autocomplete') || x.getAttribute('aria-haspopup')) return null;
    const s = [x.getAttribute('aria-label'), x.placeholder, x.getAttribute('data-automation-id'), x.id, x.name].join(' ');
    if (/month|\bmm\b/i.test(s)) return ['Month', 2]; if (/\bday\b|\bdd\b|datesectionday/i.test(s)) return ['Day', 2];
    if (/year|\byyyy\b/i.test(s)) return ['Year', 4]; return null; };
  if (e.tagName !== 'INPUT' || !kind(e)) return null;
  let g = e.parentElement;
  for (let i = 0; i < 5 && g; i++, g = g.parentElement) {
    const ins = [...g.querySelectorAll('input:not([type=hidden])')];
    if (ins.length > 3) return null;
    if (ins.length >= 2 && ins.every(kind)) {
      let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
      return {segs: ins.map(x => ({name: kind(x)[0], len: kind(x)[1], value: x.value || ''})),
              idx: ins.indexOf(e), focused: ins.indexOf(a)};
    }
  }
  return null; }"""
SEGS_JS = r"""(e, k) => { let g = e.parentElement;
  const act = () => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; };
  for (let i = 0; i < 5 && g; i++, g = g.parentElement) { const ins = [...g.querySelectorAll('input:not([type=hidden])')];
    if (ins.length >= 2 && ins.length <= 3 && ins.includes(e)) {
      if (k !== null) { ins[k].focus(); if (ins[k].select) ins[k].select(); }
      return {vals: ins.map(x => x.value || ''), focused: ins.indexOf(act())}; } }
  return {vals: [], focused: -1}; }"""
EXAMPLE = {'Month': '05', 'Day': '01', 'Year': '2028'}
# Mark an element for a locator (evaluate_handle(...).as_element() is not reliable here): data-cdp-pick=1 on box k.
BOX_JS = r"""(e, k) => { document.querySelectorAll('[data-cdp-pick]').forEach(x => x.removeAttribute('data-cdp-pick'));
  let g = e.parentElement;
  for (let i = 0; i < 5 && g; i++, g = g.parentElement) { const ins = [...g.querySelectorAll('input:not([type=hidden])')];
    if (ins.length >= 2 && ins.length <= 3 && ins.includes(e)) { ins[k].setAttribute('data-cdp-pick', '1'); return true; } }
  return false; }"""


MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November',
          'December']
ICON_JS = r"""(e) => { document.querySelectorAll('[data-cdp-pick]').forEach(x => x.removeAttribute('data-cdp-pick'));
  let g = e.parentElement;  // the calendar button of this date: in the nearest ancestor that has one
  for (let i = 0; i < 5 && g; i++, g = g.parentElement) {
    const ic = g.querySelector('[data-automation-id=dateIcon]'); if (ic) { ic.setAttribute('data-cdp-pick', '1'); return true; } }
  return false; }"""
PICKER_YEAR_JS = r"""() => { const l = [...document.querySelectorAll('[data-automation-id=monthPickerSpinnerLabel]')].find(x => x.offsetParent);
  return l ? l.textContent.trim() : null; }"""


def pick_month(p, tg, segs):
    """Workday Month/Year dates: the typed boxes show the date, but Workday's form keeps it empty ('The field From is
    required' on save) until the date is chosen in its calendar. So after typing, open the calendar (the dateIcon in
    the same group), move to the typed year and click the typed month. Returns a note, or '' when this is not such a
    widget (then the caller leaves the group with Tab as before)."""
    if [s['name'] for s in segs] != ['Month', 'Year']:
        return ''
    try:
        if not tg.el.evaluate(ICON_JS):
            return ''
    except browser.PWError:
        return ''
    vals = tg.el.evaluate(SEGS_JS, None)['vals']
    try:
        month, year = int(re.sub(r'\D', '', vals[0]) or 0), re.sub(r'\D', '', vals[1])
    except (IndexError, ValueError):
        return ''
    if not 1 <= month <= 12 or len(year) != 4:
        return ''
    tg.el.owner_frame().locator('[data-cdp-pick]').first.click(force=True, timeout=CLICK_MS)
    shown = None
    for _ in range(40):  # open, then step the year spinner toward the typed year
        time.sleep(0.25)
        shown = p.evaluate(PICKER_YEAR_JS)
        if not shown or not shown.isdigit():
            continue
        if shown == year:
            break
        side = 'Left' if int(shown) > int(year) else 'Right'
        p.locator('[data-automation-id=monthPicker%sSpinner]:visible' % side).first.click(timeout=CLICK_MS)
    if shown != year:
        p.keyboard.press('Escape')
        metrics.log('type', False, why='date_picker', label='', got=shown or '')
        return 'the Workday calendar did not open on %s (it showed %s); the typed date may not count, check for a required error after saving' % (year, shown)
    # tiles Jan..Dec in order; the label text differs on the tile already marked as selected, so pick by place
    tile = p.locator('[data-automation-id=monthPickerTile]:visible').nth(month - 1)
    tile.click(timeout=CLICK_MS)
    time.sleep(0.4)
    return 'also chose %s %s in the Workday calendar, which is what makes Workday count the date' % (MONTHS[month - 1], year)


def focus_box(p, tg, k):
    """Put focus in box k with a real mouse click at the box's place, as a person does (Workday draws a display
    element over each box, dateSection<Month|Year>-display, that takes the click and hands focus to the box).
    Falls back to script focus when the click lands elsewhere."""
    try:
        if tg.el.evaluate(BOX_JS, k):
            box = tg.el.owner_frame().locator('[data-cdp-pick]').first
            box.scroll_into_view_if_needed(timeout=CLICK_MS)
            box.click(force=True, timeout=CLICK_MS)  # force: the display element on top is meant to get the click
            time.sleep(0.15)
            r = tg.el.evaluate(SEGS_JS, None)
            if r['focused'] == k:
                return r
    except browser.PWError:
        pass
    return tg.el.evaluate(SEGS_JS, k)


def type_date(p, tg, value, date, args):
    """Fill a Month/Day/Year box group one box at a time: focus the box, select what it holds, type its digits with
    key presses, then compare every box with what was meant. Never relies on the widget's own auto-advance."""
    segs = date['segs']
    names = '/'.join(s['name'] for s in segs)
    digits = re.sub(r'\D', '', value)
    if len(digits) == sum(s['len'] for s in segs):  # the whole date, e.g. 052028 for Month/Year
        plan, pos = [], 0
        for k, sg in enumerate(segs):
            plan.append((k, digits[pos:pos + sg['len']]))
            pos += sg['len']
    elif len(digits) == segs[date['idx']]['len']:  # one box
        plan = [(date['idx'], digits)]
    else:
        raise RuntimeError('this is a date in %d boxes (%s); give the whole date as %d digits (for example --value "%s") '
                           'or one box\'s digits; got %d digits' % (len(segs), names, sum(s['len'] for s in segs),
                                                                   ''.join(EXAMPLE[s['name']] for s in segs), len(digits)))
    for k, want in plan:
        r = focus_box(p, tg, k)
        if r['focused'] != k:  # the widget sent focus elsewhere (usually to the first empty box): fill boxes in order
            metrics.log('type', False, why='date_focus_moved', label=args.label or '', box=segs[k]['name'])
            raise RuntimeError('this is a date in boxes (%s); the widget would not let %s take focus (it went to %s), so it stopped there. '
                               'Give the whole date instead: type --label "%s" --value "%s"' % (
                                   names, segs[k]['name'], segs[r['focused']]['name'] if r['focused'] >= 0 else 'another element',
                                   args.label or segs[0]['name'], ''.join(EXAMPLE[s['name']] for s in segs)))
        p.keyboard.press('Control+A')
        p.keyboard.press('Backspace')
        p.keyboard.type(want, delay=60)
        time.sleep(0.2)
    picked = pick_month(p, tg, segs)
    if not picked:
        p.keyboard.press('Tab')  # leave the group so the widget validates and saves it
        time.sleep(0.4)
    vals = tg.el.evaluate(SEGS_JS, None)['vals']
    if picked:
        print('note: %s' % picked)
    bad = [(segs[k]['name'], want, vals[k] if k < len(vals) else '') for k, want in plan
           if k >= len(vals) or re.sub(r'\D', '', vals[k]).lstrip('0') != want.lstrip('0')]
    print('date field (%s): boxes now %s' % (names, ', '.join('%s=%r' % (sg['name'], v) for sg, v in zip(segs, vals))))
    if bad:
        metrics.log('type', False, why='date_mismatch', label=args.label or '', got=vals)
        record('type date', tg, args, value, '/'.join(vals), ok=False)
        print('ERROR: %s; take a screenshot before trying again, and check --nth picks the right date (each date on the page '
              'is its own group)' % '; '.join('%s shows %r, meant %r' % b for b in bad))
        print(browser.state_line(p))
        sys.exit(1)
    metrics.log('type', True, how='date', label=args.label or '')
    record('type date', tg, args, value, '/'.join(vals))
    print(browser.state_line(p))


# A code split into one box per character (4 to 8 boxes that each take one character): the page moves focus to the
# next box itself, so it is filled box by box with key presses and the joined result is checked.
SPLIT_JS = r"""(e, k) => {
  const one = x => x.tagName === 'INPUT' && x.type !== 'hidden' && (x.maxLength === 1 || /digit|character \d|char \d/i.test(x.getAttribute('aria-label') || ''));
  if (!one(e)) return null;
  const act = () => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; };
  for (let g = e.parentElement, i = 0; i < 4 && g; i++, g = g.parentElement) {
    const ins = [...g.querySelectorAll('input:not([type=hidden])')];
    if (ins.length >= 4 && ins.length <= 8 && ins.every(one)) {
      if (k !== null) { ins[k].focus(); if (ins[k].select) ins[k].select(); }
      return {n: ins.length, focused: ins.indexOf(act()), joined: ins.map(x => x.value || '').join('')};
    }
  }
  return null; }"""


def type_split(p, tg, value, split, args):
    chars = re.sub(r'\s|-', '', value)
    if len(chars) != split['n']:
        raise RuntimeError('this code is split into %d boxes; give all %d characters in one --value (got %d)' % (split['n'], split['n'], len(chars)))
    for k, ch in enumerate(chars):
        r = tg.el.evaluate(SPLIT_JS, k)
        if r['focused'] != k:
            print('note: box %d did not keep focus (the page moved it to box %d); typing there' % (k + 1, r['focused'] + 1))
        p.keyboard.type(ch, delay=40)
    time.sleep(0.5)
    got = tg.el.evaluate(SPLIT_JS, None)
    ok = bool(got) and got['joined'] == chars
    metrics.log('type', ok, how='split_code', boxes=split['n'])
    print('code in %d boxes: typed %d characters; the boxes %s' % (split['n'], len(chars), 'now hold them all' if ok else
          'hold %d characters, not the code typed: take a screenshot' % len((got or {}).get('joined', ''))))
    print(browser.state_line(p))
    if not ok:
        sys.exit(1)


def iso_date(value):
    """'2028-05-01', '05/01/2028' or '20280501' as YYYY-MM-DD (for <input type=date>), else None."""
    v = value.strip()
    m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', v) or re.match(r'^(\d{4})(\d{2})(\d{2})$', v)
    if m:
        y, mo, d = m.groups()
    else:
        m = re.match(r'^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$', v)
        if not m:
            return None
        mo, d, y = m.groups()
    return '%s-%02d-%02d' % (y, int(mo), int(d))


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
    if tg.info['tag'] not in ('input', 'textarea') and not tg.el.evaluate('e => e.isContentEditable'):
        # the label matched text (a date box's 'MM' display), and the click focused the real box: use that box
        act = track(p.evaluate_handle("() => { let a = document.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; }")).as_element()
        if act and act.evaluate(DATE_JS):
            tg.el = act
            print('note: the label matched text, not a box; using the date box the click focused')
    if tg.info['type'] in ('date', 'month') and value:  # native date input: key presses depend on the locale, so set it
        iso = iso_date(value) if tg.info['type'] == 'date' else (re.match(r'^\d{4}-\d{2}$', value.strip()) and value.strip())
        if not iso:
            raise RuntimeError('this is a native %s input; give the date as YYYY-MM-DD (or MM/DD/YYYY)' % tg.info['type'])
        tg.el.fill(iso if tg.info['type'] == 'date' else iso, timeout=CLICK_MS)
        got = tg.el.evaluate('e => e.value')
        metrics.log('type', got == iso, how='native_date', label=args.label or '')
        record('type date', tg, args, iso, got, ok=got == iso)
        print('native date input now holds %r%s' % (got, '' if got == iso else ' (meant %r)' % iso))
        print(browser.state_line(p))
        if got != iso:
            sys.exit(1)
        return
    tg.el.evaluate('e => e.focus()')
    if args.clear:
        tg.el.evaluate("e => { if (e.select) e.select(); else document.execCommand('selectAll'); }")
        p.keyboard.press('Delete')
    split = tg.el.evaluate(SPLIT_JS, None) if value else None
    if split:
        type_split(p, tg, value, split, args)
        return
    date = tg.el.evaluate(DATE_JS) if value else None
    if date:
        type_date(p, tg, value, date, args)
        return
    if value:
        foc = tg.el.evaluate(FOCUS_JS)
        if foc not in ('ok', 'iframe'):
            metrics.log('type', False, why='focus_elsewhere', focus=foc, label=args.label or '')
            raise RuntimeError('focus is on a different element (%s), not the target; nothing typed. An open dropdown or popup is probably stealing focus: press Escape (cdp_act.py key Escape), click the target again, or for an address/city autocomplete type then pick the suggestion' % foc)
        p.keyboard.insert_text(value)
        if tg.el.evaluate("e => /^dateSection/.test(e.getAttribute('data-automation-id') || '')"):
            p.keyboard.press('Tab')  # a lone Workday date box (Year only) counts its value only once focus leaves it
            time.sleep(0.3)
    elif args.clear:
        p.keyboard.press('Tab')  # many forms save a field when it loses focus
        time.sleep(0.3)
    o = tg.el.evaluate("e => { const v = (e.value !== undefined ? e.value : e.innerText) || ''; return {len: v.length, at: v.includes('@')}; }")
    if not value and args.clear:
        print('cleared: field now holds %d chars%s' % (o['len'], '' if not o['len'] else ' (NOT empty: take a screenshot)'))
        metrics.log('type', o['len'] == 0, how='clear', label=args.label or '')
        record('clear', tg, args, '', '' if not o['len'] else '(%d chars left)' % o['len'], ok=o['len'] == 0)
    else:
        print('typed %d chars; field now holds %d chars%s%s' % (len(value), o['len'], '; contains @' if o['at'] else '', note))
        if value and o['len'] < len(value) and not args.secret:
            print('WARNING: the field holds fewer characters than were typed; it may limit or reformat input, or the text went elsewhere')
        metrics.log('type', o['len'] >= len(value) or bool(args.secret), how='text', label=args.label or '')
        if not args.secret:  # passwords and the account email are never recorded
            record('type', tg, args, value[:300], ok=o['len'] >= len(value))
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
    if args.amount in ('top', 'bottom'):
        smooth_scroll.scroll_page(p, args.amount)
    else:
        w, h = p.evaluate('() => [innerWidth, innerHeight]')
        p.mouse.move(w / 2, h / 2)
        p.mouse.wheel(0, float(args.amount))
    # Firefox scrolls smoothly: wait until the position stops moving (up to 3 s) before reporting it
    last, end = None, time.time() + 3
    while time.time() < end:
        time.sleep(0.25)
        y = p.evaluate('() => [scrollX, scrollY, document.scrollingElement && document.scrollingElement.scrollTop]')
        if y == last:
            break
        last = y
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
    record('select', tg, args, args.value, r['chosen'])
    print(browser.state_line(p))


CHECKED_JS = r"""(e) => {
  if (typeof e.checked === 'boolean' && /^(radio|checkbox)$/.test(e.type || '')) return e.checked;
  let c = e; for (let i = 0; i < 4 && c; i++, c = c.parentElement) { const a = c.getAttribute && c.getAttribute('aria-checked'); if (a) return a === 'true'; }
  if (e.tagName === 'BUTTON') {  // a Yes / No row of plain buttons: read aria state, else a selected-looking class on one of them
    for (const k of ['aria-pressed', 'aria-selected']) { const a = e.getAttribute(k); if (a === 'true' || a === 'false') return a === 'true'; }
    const ds = e.getAttribute('data-state'); if (ds) return /^(on|checked|active|selected)$/.test(ds);
    const SELC = /(^|[\s_-])(selected|active|checked|pressed|is-?selected|is-?active)([\s_-]|$)/i;
    const sib = e.parentElement ? [...e.parentElement.children].filter(x => x.tagName === 'BUTTON') : [e];
    if (SELC.test(e.className || '')) return true;
    if (sib.some(x => x !== e && SELC.test(x.className || ''))) return false;
  }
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
        record('check', tg, args, 'checked' if want else 'unchecked', 'already')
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
        record('check', tg, args, 'checked' if want else 'unchecked', 'unverified')
    elif now == want:
        print('now %s (via %s)' % ('checked' if want else 'unchecked', how))
        metrics.log('check', True, how=how, host=host)
        record('check', tg, args, 'checked' if want else 'unchecked', 'checked' if now else 'unchecked')
    else:
        metrics.log('check', False, why='state did not change after 4 methods', host=host)
        record('check', tg, args, 'checked' if want else 'unchecked', 'checked' if now else 'unchecked', ok=False)
        print('ERROR: still %s after a real click, label click, element.click() and setting it directly. Take a screenshot to see what the page shows, and read any validation message; if the page shows the right choice, move on.' % ('checked' if now else 'unchecked'))
        sys.exit(1)
    print(browser.state_line(p))


# The upload slot around a file input: its question text and any file names already shown there.
# Dropzones (React, Workday) often clear or replace the <input> once they have taken the file, so the slot's
# text, not input.files, is what shows whether the upload worked.
SLOT_JS = r"""(e) => {
  const n = s => (s || '').replace(/\s+/g, ' ').trim();
  let c = e.parentElement, slot = c, label = '';
  for (let i = 0; i < 8 && c; i++, c = c.parentElement) {
    const t = n(c.innerText);
    if (t.length > 700 || c.querySelectorAll('input[type=file]').length > 1) break;
    slot = c; if (!label && t) label = t;
  }
  const text = slot ? n(slot.innerText) : '';
  const files = [...new Set(text.match(/[\w\-. ()]{1,80}\.(pdf|docx?|rtf|txt|odt)\b/gi) || [])].map(s => s.trim());
  const remove = /\b(remove|delete|replace) (file|attachment|resume|cv)\b|\b(remove|delete)\b/i.test(text);
  for (const o of document.querySelectorAll('[data-cdp-slot]')) o.removeAttribute('data-cdp-slot');
  if (slot) slot.setAttribute('data-cdp-slot', '1');
  return {label: label.slice(0, 80), files: files.slice(0, 5), remove: remove, text: text.slice(0, 700),
          count: e.files ? e.files.length : -1};
}"""


# Marks the file input that belongs to an element: itself, one inside it, else the one in the tightest ancestor that holds
# exactly one (a "Select files" button or drop zone whose real input is hidden). False when there is none.
FILE_INPUT_OF_JS = r"""(e) => {
  const F = 'input[type=file]';
  const find = () => {
    if (e.matches(F)) return e;
    const inside = e.querySelectorAll(F);
    if (inside.length === 1) return inside[0];
    for (let c = e.parentElement, i = 0; i < 8 && c; i++, c = c.parentElement) {
      const f = c.querySelectorAll(F);
      if (f.length === 1) return f[0];
      if (f.length > 1) return null;
    }
    return null;
  };
  const f = find();
  for (const o of document.querySelectorAll('[data-cdp-file]')) o.removeAttribute('data-cdp-file');
  if (f) f.setAttribute('data-cdp-file', '1');   // handles cannot be returned here, so the input is marked and looked up
  return !!f;
}"""


def cmd_upload(sess, args):
    t, p = page_of(sess, args)
    if not os.path.isfile(args.file):
        raise RuntimeError('file not found: ' + args.file)
    k = args.nth or 0
    hit, total = None, 0
    sel, frames = args.sel, list(p.frames)
    if args.ref:
        sel, scope = ref_scope(p, args.ref)
        frames = [fr for _, fr in scope]
    elif not sel:
        raise RuntimeError('give --ref or --sel')
    for scope in ([frames, [fr for _, fr in ref_scope(p, args.ref, True)[1]]] if args.ref else [frames]):  # a ref: its frame, else any
        for fr in scope:
            try:
                loc = fr.locator(sel)
                n = loc.count()
            except browser.PWError:
                continue
            total += n
            if hit is None and k < n:
                hit = (fr, loc.nth(k))
            elif hit is None:
                k -= n
        if hit:
            break
    if not hit and args.ref:
        raise RefGone(args.ref)
    if not hit:
        raise RuntimeError('no element matches %r (searched every frame and open shadow root). If the form already shows '
                           'the resume (a file name with Remove/Delete), it is attached: do not upload again' % sel)
    fr, loc = hit
    tag = ' [in iframe %s]' % browser.host_of(fr.url) if fr.parent_frame else ''
    el = track(loc.element_handle(timeout=5000))
    if not el.evaluate(FILE_INPUT_OF_JS):
        print('ERROR: %s %s is not a file slot (no file input inside or around it). Use the ref of a file question or its upload button '
              'from cdp_dom.py' % ('ref' if args.ref else 'selector', args.ref or sel))
        sys.exit(1)
    el = track(fr.locator('[data-cdp-file]').first.element_handle(timeout=5000))
    before = el.evaluate(SLOT_JS)
    print('file input #%d of %d%s, slot text: %r' % (args.nth or 0, total, tag, before['label']))
    if before['files']:
        print('note: this slot already shows %s before uploading' % ', '.join(before['files']))
    el.set_input_files(args.file, timeout=10000)
    base = os.path.basename(args.file)
    stem = os.path.splitext(base)[0].lower()
    time.sleep(1.5)  # dropzones read the file, then re-render the slot
    try:
        after = el.evaluate(SLOT_JS) if el.evaluate('e => e.isConnected') else None
    except browser.PWError:
        after = None
    if after is None:  # the input was replaced: read the marked slot, else the frame's text
        try:
            after = fr.evaluate("""() => { const d = document.querySelector('[data-cdp-slot]');
              const t = ((d || document.body).innerText || '').replace(/\\s+/g, ' ');
              return {count: -1, text: t.slice(0, 20000), files: [], remove: /\\b(remove|delete)\\b/i.test(t), label: ''}; }""")
        except browser.PWError:
            after = {'count': -1, 'text': '', 'files': [], 'remove': False, 'label': ''}
    shows = stem in after['text'].lower()
    ok = after['count'] > 0 or shows
    print('uploaded %s%s: input holds %s file(s); slot %s the file name%s' % (
        base, tag, after['count'] if after['count'] >= 0 else 'no longer present (replaced by the page)',
        'shows' if shows else 'does NOT show', ', with a remove control' if after['remove'] else ''))
    metrics.log('upload', ok, host=browser.host_of(fr.url), files=after['count'], shows=shows)
    answers.log('set', cmd='upload', label=before['label'][:120], value=base, path=os.path.abspath(args.file), shown='attached' if ok else 'not attached', ok=ok,
                host=browser.host_of(fr.url))
    if not ok:
        print('ERROR: the page shows no sign it took the file. Take a screenshot; check this is the right slot '
              '(slot text above; another --nth may be the resume slot), and whether the resume already shows elsewhere')
        print(browser.state_line(p))
        sys.exit(1)
    if before['files'] and stem in ' '.join(before['files']).lower():
        print('note: the same file name was shown before, so a replace cannot be told apart from no change; that is fine, the resume is attached')
    print(browser.state_line(p))


OPTIONS_JS = """([alts, skip, inList, stamp]) => {
  const norm = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
  let roots = [document];
  (function add(r) { for (const e of r.querySelectorAll('*')) if (e.shadowRoot) { roots.push(e.shadowRoot); add(e.shadowRoot); } })(document);
  const trig = window.__cdpTrigger;
  // the list the trigger says it controls, when it names one that is open: options elsewhere (another list, a side panel) are ignored
  const ids = trig && trig.isConnected ? ((trig.getAttribute('aria-controls') || '') + ' ' + (trig.getAttribute('aria-owns') || '')).split(/\\s+/).filter(Boolean) : [];
  const owned = ids.map(i => trig.getRootNode().getElementById ? trig.getRootNode().getElementById(i) : document.getElementById(i)).filter(x => x && x.getBoundingClientRect().height > 0);
  if (owned.length) roots = owned;
  if (inList) {  // only the list the last option was clicked in (a category's sub-list replaces its items in place)
    const L = window.__cdpList;
    if (!L || !L.isConnected || L.getBoundingClientRect().height <= 0) return {n: 0, texts: [], text: null, el: null};
    roots = [L];
  }
  const SEL = '[role=option],[role=menuitem],[role=treeitem],[data-automation-id=promptOption],[data-automation-id=menuItem],[role=listbox] li,[role=menu] li,ul[class*=listbox] li,ul[class*=dropdown] li,ul[class*=select] li,li[class*=option],div[class*=option]';
  const seen = new Set(), opts = [];
  for (const r of roots) for (const e of r.querySelectorAll(SEL)) {
    if (seen.has(e) || (trig && (e === trig || trig.contains(e)))) continue;
    seen.add(e);
    const b = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    if (b.width <= 0 || b.height <= 0 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    const raw = (e.innerText || e.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim(), t = norm(raw);
    if (!t || t.length > 120 || (skip && t === skip)) continue;
    opts.push([e, t, raw]);
  }
  let hit = null;
  for (const a of alts.map(norm)) {
    hit = opts.find(o => o[1] === a) || opts.find(o => o[1].startsWith(a)) || opts.find(o => o[1].includes(a) && o[1].length < a.length + 30);
    if (hit) break;
  }
  // stamp: give the options refs (the same scheme as dom.js) so one can be picked with click --ref
  const refOf = __REF_OF__;
  const refs = stamp ? opts.slice(0, 60).map(o => [refOf(o[0]), o[2]]) : [];
  return {n: opts.length, texts: opts.map(o => o[2]).slice(0, 30), text: hit ? hit[2] : null, el: hit ? hit[0] : null, refs: refs};
}""".replace('__REF_OF__', REF_JS)

SHOWN_JS = """(e) => {
  if (e.tagName === 'SELECT') return ((e.selectedOptions && e.selectedOptions[0] && e.selectedOptions[0].text) || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  let ms = e.closest && e.closest('[data-automation-id=multiSelectContainer]');  // multiselect: the chips are the answer, the input only holds search text
  for (let c = e.parentElement, i = 0; !ms && i < 3 && c; i++, c = c.parentElement)
    if (c.querySelector('[data-automation-id=selectedItemList]') && c.querySelectorAll('input:not([type=hidden])').length === 1) ms = c;
  if (ms) return [...ms.querySelectorAll('[data-automation-id=selectedItem]')].map(x => (x.innerText || '').replace(/\\s+/g, ' ').trim()).filter(Boolean).join(', ').slice(0, 80);
  if (e.tagName === 'BUTTON') return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  if (e.value !== undefined && e.value !== '' && e.type !== 'checkbox') return String(e.value).replace(/\\s+/g, ' ').trim().slice(0, 80);
  let c = e;
  const shownCtrl = x => { const r = x.getBoundingClientRect(); const cs = getComputedStyle(x); return r.width > 2 && r.height > 2 && cs.opacity !== '0' && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  for (let i = 0; i < 5 && c; i++, c = c.parentElement) {
    if (i && [...c.querySelectorAll('input:not([type=hidden]):not([type=radio]):not([type=checkbox]),select,textarea,button[aria-haspopup],[role=combobox]')].filter(shownCtrl).length > 1) break;  // never another field's value
    const v = c.querySelector && c.querySelector('[class*=singleValue],[class*=single-value],[class*=multiValue],[class*=multi-value],[data-automation-id=selectedItem]');
    if (v && (v.innerText || '').trim()) return v.innerText.replace(/\\s+/g, ' ').trim().slice(0, 80);
  }
  return (e.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80); }"""


def shown(tg, page, args):
    """The value a person would see in the control (react-select and Workday keep it outside the input)."""
    try:
        return tg.el.evaluate(SHOWN_JS)
    except browser.PWError:  # the trigger was re-rendered: find it again
        return resolve(page, args).el.evaluate(SHOWN_JS)


def find_option(page, alts, skip=None, in_list=False, refs=None):
    """Look for a visible option matching alts in every frame. Returns (handle or None, text, n, texts).
    With a list as refs, the options get refs and (ref, text) pairs are appended to it."""
    n, texts = 0, []
    for k, fr in enumerate(page.frames):
        try:
            h = track(fr.evaluate_handle(OPTIONS_JS, [alts, skip, in_list, refs is not None]))
            meta = h.evaluate('r => ({n: r.n, texts: r.texts, text: r.text, refs: r.refs})')
        except browser.PWError:
            continue
        n += meta['n']
        texts += meta['texts']
        if refs is not None:
            refs += [('f%d:%s' % (k, r) if k else r, t) for r, t in meta['refs']]
        if meta['text']:
            return track(h.get_property('el')).as_element(), meta['text'], n, texts
    return None, None, n, texts[:30]


def cmd_dropdown(sess, args):
    """Custom (non-native) dropdown: Workday prompts, Oracle comboboxes, React selects."""
    t, p = page_of(sess, args)
    if not args.value and not args.list:
        raise RuntimeError('give --value, or --list to only read the options')
    alts = [a.strip() for a in (args.value or '').split('|') if a.strip()]
    if args.label and norm(args.label).replace(' required', '') in BLANK:
        raise RuntimeError('--label %r is the empty-answer placeholder, which every unanswered dropdown shows; give the '
                           'question text instead (--label "<words of the question>"), or --near "<question>"' % args.label)
    try:
        tg = resolve(p, args)
    except RuntimeError:
        metrics.log('dropdown', False, why='no_target', label=args.label or args.near or '')
        raise
    if tg.info['tag'] == 'select' and not args.list:  # a native <select>: choose the option directly
        r = tg.el.evaluate("""(e, alts) => { const n = s => (s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
          for (const a of alts.map(n)) { const o = [...e.options].find(o => n(o.text) === a || n(o.value) === a) || [...e.options].find(o => n(o.text).startsWith(a));
            if (o) return {value: o.value, text: o.text.trim()}; }
          return {options: [...e.options].map(o => o.text.trim()).slice(0, 30)}; }""", alts)
        if 'value' not in r:
            metrics.log('dropdown', False, why='no_option', label=args.label or '', tag='select', host=tg.host())
            raise RuntimeError('native select: no option matches %s; options: %s' % (alts, r['options']))
        tg.el.select_option(value=r['value'], timeout=CLICK_MS)
        after = shown(tg, p, args)
        ok = norm(after) == norm(r['text'])
        metrics.log('dropdown', ok, how='native_select', label=args.label or '', host=tg.host())
        record('dropdown', tg, args, args.value, after, ok=ok)
        print('native select: chose %r; it now shows %r' % (r['text'], after))
        print(browser.state_line(p))
        if not ok:
            sys.exit(1)
        return
    before = shown(tg, p, args)
    print('dropdown %s %r currently shows %r' % (tg.info['tag'], tg.info['text'] or args.label or args.text or args.sel, before))
    if not args.list and before and before.lower() not in BLANK and same_answer(before, alts):
        print('already set to %r (matches %s); left unchanged' % (before, alts))
        metrics.log('dropdown', True, how='already_set', label=args.label or '', value=before)
        record('dropdown', tg, args, args.value, before)
        print(browser.state_line(p))
        return
    tg.el.evaluate('e => { window.__cdpTrigger = e; }')
    keep_open = bool(args.list and args.ref)  # a list read by ref stays open so an option can be clicked by its ref
    stamp = keep_open or bool(args.list and args.json)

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
        refs = [] if stamp else None
        _, _, n, texts = find_option(p, ['\x00'], refs=refs)
        left_open = bool(keep_open and refs)
        if args.json:  # one line: {"n": all options, "options": [{ref, text}] (the first 60), "left_open": bool}
            print(json.dumps({'n': n, 'options': [{'ref': r, 'text': t} for r, t in refs], 'left_open': left_open}, ensure_ascii=False))
        else:
            print('options (%d): %s' % (n, texts if texts else 'none rendered (an async list may need typed text: type a few letters, then run dropdown --list again)'))
            for r, t in (refs if keep_open else []):
                print('  %s | %s' % (r, t))
            if left_open:
                print('the list is left open: pick one with `click --ref <ref above>` (key Escape closes it)')
        if not left_open:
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
        try:  # remember the list this option sits in, to tell a category (the list stays open with new items) from a pick
            opt.evaluate("o => { window.__cdpList = o.closest('[role=listbox],[role=menu],[role=tree],[data-automation-id=activeListContainer],ul') || o.parentElement; }")
        except browser.PWError:
            pass
        smooth_scroll.bring_into_view(opt)
        try:
            opt.click(timeout=CLICK_MS)
        except browser.PWError:
            opt.click(force=True, timeout=CLICK_MS)
        time.sleep(0.6)
        print('clicked option %r' % text)
        mid = shown(tg, p, args)
        if mid == before or norm(mid) in BLANK:
            time.sleep(0.8)  # some widgets show the pick a moment later
            mid = shown(tg, p, args)
        if mid == before or norm(mid) in BLANK:  # still nothing chosen: a category opens its sub-list in the same, still open list
            sub, stext, _, stexts = find_option(p, alts, skip=norm(text), in_list=True)
            if not sub:
                _, _, _, stexts = find_option(p, ['\x00'], skip=norm(text), in_list=True)
            if stexts and set(stexts) != set(texts):
                print('that option opened a sub-list: %s' % stexts)
                if sub:
                    smooth_scroll.bring_into_view(sub)
                    try:
                        sub.click(timeout=CLICK_MS)
                    except browser.PWError:
                        sub.click(force=True, timeout=CLICK_MS)
                    time.sleep(0.6)
                    print('clicked option %r' % stext)
                    text = stext
                else:
                    metrics.log('dropdown', False, why='sub_list', label=args.label or '', want=alts[0], host=tg.host())
                    print('ERROR: %r is a category; nothing is chosen yet. Rerun with --value "%s|<one of the sub-list options above>" '
                          '(the category is opened first, then the option)' % (text, text))
                    p.keyboard.press('Escape')
                    sys.exit(1)
    else:
        p.keyboard.press('Enter')
        time.sleep(0.6)
    after = shown(tg, p, args)
    print('field now shows %r' % after)
    # Unchanged text is a success only when it is the answer wanted, or a short form of the clicked option
    # (a flag + dial code widget reads "+1" before and after picking "Canada (+1)").
    unchanged_ok = after == before and (same_answer(after, alts) or bool(opt and after and norm(after) in norm(text)))
    if after.lower() in BLANK or (after == before and not unchanged_ok):
        metrics.log('dropdown', False, label=args.label or '', want=alts[0], tag=tg.info['tag'], host=tg.host(),
                    before=before, after=after, clicked=text or '', nth=args.nth or 0)
        record('dropdown', tg, args, args.value, after, ok=False)
        print('ERROR: the field did not change: it still shows %r, not %r%s. Options visible: %s' % (
            after, alts[0], ' (an option was clicked, but the field did not take it: check that --label names the question, not the current answer, and that the click did not land in another list such as the Simplify panel)' if opt else '',
            texts if texts else 'none (the list never rendered; try cdp_dom.py, then --force on the trigger, then VNC)'))
        sys.exit(1)
    if not same_answer(after, alts) and not (opt and norm(after) in norm(text)):
        print('WARNING: the field now shows %r, which does not match %s; check it is the answer you meant' % (after, alts))
    metrics.log('dropdown', True, how='clicked' if opt else 'enter', label=args.label or '', host=tg.host())
    record('dropdown', tg, args, args.value, after)
    print(browser.state_line(p))


def cmd_cookies(sess, args):
    """Delete one site's cookies (its domain and subdomains). Ends that site's sign-in; other sites are untouched."""
    t, p = page_of(sess, args)
    site = args.site.strip().lower().lstrip('.')
    if '.' not in site or '/' in site:
        raise RuntimeError('give a site domain such as teradata.com (no scheme or path)')
    ctx = p.context

    def matching():
        return [c for c in ctx.cookies() if c['domain'].lstrip('.') == site or c['domain'].lstrip('.').endswith('.' + site)]
    hit = matching()
    # The browser refuses clear_cookies with a filter (it would clear every site), so each matching cookie is
    # overwritten with an already expired copy, which the browser then deletes.
    if hit:
        # (name, domain, path) identify a cookie; SameSite does not, and None would need Secure, so Lax is used
        ctx.add_cookies([{k: c[k] for k in ('name', 'domain', 'path', 'secure', 'httpOnly') if k in c}
                         | {'value': '', 'expires': 1, 'sameSite': 'Lax'} for c in hit])
    left = matching()
    if left:
        raise RuntimeError('%d of %d cookie(s) for %s could not be deleted (%s)' % (len(left), len(hit), site, ', '.join(sorted({c['name'] for c in left}))[:200]))
    print('deleted %d cookie(s) for %s (%s); sign in again if the site asks' % (len(hit), site, ', '.join(sorted({c['domain'] for c in hit})) or 'none were set'))
    metrics.log('cookies_clear', True, host=site, n=len(hit))


def cmd_shot(sess, args):
    t, p = page_of(sess, args)
    path = args.path or os.path.join(config.SCRATCH, 'shot.png')
    p.screenshot(path=path, full_page=bool(args.full), timeout=20000)
    print('saved %s (%d bytes)' % (path, os.path.getsize(path)))


LOOK_JS = """() => ({url: location.href, x: Math.round(scrollX), y: Math.round(scrollY), w: innerWidth, h: innerHeight,
  dpr: devicePixelRatio})"""
# What sits at a viewport point, and whether it looks like a control that moves the form on (Next, Submit, Apply ...).
AT_JS = r"""([x, y]) => { const n = s => (s || '').replace(/\s+/g, ' ').trim();
  let e = document.elementFromPoint(x, y);
  if (!e) return {tag: '', text: '', frame: ''};
  const frame = e.tagName === 'IFRAME' ? (e.src || '(iframe)') : '';
  const c = e.closest('button,a,[role=button],input,select,textarea,label,[role=option],[role=radio],[role=checkbox]') || e;
  const text = n(c.innerText || c.value || c.getAttribute('aria-label') || c.title || '').slice(0, 120);
  return {tag: c.tagName.toLowerCase(), type: (c.getAttribute('type') || '').toLowerCase(), role: c.getAttribute('role') || '',
          text, frame, href: c.href || ''}; }"""
FOCUSED_JS = r"""() => { const n = s => (s || '').replace(/\s+/g, ' ').trim(); let e = document.activeElement; let depth = 0;
  while (e && e.tagName === 'IFRAME' && depth < 1) { try { e = e.contentDocument.activeElement; } catch (x) { return {tag: 'iframe', label: '(inside a frame from another site)'}; } depth++; }
  if (!e || e === document.body) return {tag: '', label: ''};
  const lab = (e.labels && e.labels[0] ? e.labels[0].innerText : '') || e.getAttribute('aria-label') || e.placeholder || e.name || '';
  return {tag: e.tagName.toLowerCase(), type: (e.getAttribute('type') || '').toLowerCase(), label: n(lab).slice(0, 120),
          editable: !!(e.isContentEditable || /^(input|textarea)$/i.test(e.tagName))}; }"""
HAS_LINK_JS = """(u) => [...document.querySelectorAll('a[href],area[href],form[action]')].some(a => (a.href || a.action) === u)"""


def cmd_look(sess, args):
    """A viewport screenshot in CSS pixels (the same pixels `click --xy` takes) and what it was taken of, as JSON."""
    t, p = page_of(sess, args)
    path = args.path or os.path.join(config.SCRATCH, 'look.png')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    p.screenshot(path=path, scale='css', timeout=20000)
    meta = p.evaluate(LOOK_JS)
    print(json.dumps(dict(meta, path=path, tab=t['id'])))


def cmd_at(sess, args):
    """What is at viewport point x, y (top frame; a point inside an iframe names the frame), as JSON."""
    t, p = page_of(sess, args)
    print(json.dumps(p.evaluate(AT_JS, list(args.xy))))


def cmd_focus(sess, args):
    """The focused element (label, tag, whether it takes text), as JSON."""
    t, p = page_of(sess, args)
    print(json.dumps(p.evaluate(FOCUSED_JS)))


def cmd_type_text(sess, args):
    """Type text at the focused element with the keyboard (for controls no ref reaches). The text is never echoed."""
    t, p = page_of(sess, args)
    p.keyboard.type(args.value, delay=30)
    print('typed %d characters at the focus' % len(args.value))
    print(browser.state_line(p))


def cmd_has_link(sess, args):
    """Exit 0 when some frame of the page links to exactly that URL (a link, image map or form target), else 1."""
    t, p = page_of(sess, args)
    for fr in p.frames:
        try:
            if fr.evaluate(HAS_LINK_JS, args.url):
                print('linked')
                return 0
        except browser.PWError:
            continue
    print('not linked')
    return 1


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
    except browser.PWError:
        return False


def _frame_count(fr, sel):
    try:
        return fr.locator(sel).count() > 0
    except browser.PWError:
        return False


APPLY_BTN = re.compile(r'^\W*apply\s+with\s+auto[\s-]?fill\W*$', re.I)
APPLIED_Q = re.compile(r'(have|did)\s+you\s+(already\s+)?appl(y|ied)|applied\s+(to|for)\s+(this|the)\s+(job|position|role)', re.I)
YES_BTN = re.compile(r'^\W*yes\b', re.I)


def _applied_prompt(p):
    """(question locator, Yes locator) of a visible 'have you applied?' popup in any frame of p, else None."""
    for fr in p.frames:
        try:
            qs = fr.get_by_text(APPLIED_Q)
            for i in range(min(qs.count(), 5)):
                q = qs.nth(i)
                if not q.is_visible():
                    continue
                box = q.locator('xpath=ancestor-or-self::*[.//button or .//*[@role="button"]][1]')
                for yes in (box.get_by_role('button', name=YES_BTN), box.get_by_text(YES_BTN)):
                    if yes.count() and yes.first.is_visible():
                        return q, yes.first
        except browser.PWError:
            continue
    return None


def _apply_button(p):
    for fr in p.frames:
        for loc in (fr.get_by_role('button', name=APPLY_BTN), fr.get_by_text(APPLY_BTN)):
            try:
                if loc.count() and loc.first.is_visible():
                    return loc.first
            except browser.PWError:
                continue
    return None


def cmd_jobright_check(sess, args):
    """Jobright shows "Apply with autofill" only for jobs not yet applied to; without it the job is already applied."""
    t, p = page_of(sess, args)
    if 'jobright.ai' not in p.url:
        print('ERROR: the tab is not a jobright.ai page (%s)' % p.url[:100])
        sys.exit(1)
    try:
        p.wait_for_load_state('load', timeout=15000)
    except browser.PWError:
        pass
    end = time.time() + 12  # the page is drawn by script: give the button time to appear
    while time.time() < end:
        if _apply_button(p):
            print('APPLY_BUTTON: Jobright shows "Apply with autofill"; not applied yet')
            return
        time.sleep(1)
    body = ' '.join(p.inner_text('body', timeout=3000).split()).lower() if p.url else ''
    if len(body) < 200:
        print('UNKNOWN: the page looks empty or unloaded (%d characters); reload and check again' % len(body))
        sys.exit(2)
    print('NO_APPLY_BUTTON: Jobright shows no "Apply with autofill" after 12 s; it counts this job as already applied')
    sys.exit(3)


def cmd_jobright_applied(sess, args):
    """Mark the job applied on Jobright: its "Apply with autofill" press raises a "have you applied?" popup; answer Yes."""
    tabs = sess.tabs()
    if args.tab is not None:
        t, jp = sess.pick(args.tab)
    else:
        t, act = sess.pick(None)  # the active tab first (the listing just opened), else the newest Jobright tab
        jp = act if 'jobright.ai' in t['url'] else next((pg for inf, pg in reversed(tabs) if 'jobright.ai' in inf['url']), None)
        if jp is None:
            print('ERROR: no jobright.ai tab is open; open the listing URL with `new` first')
            sys.exit(1)
    before = {id(pg) for _, pg in tabs}
    sess.activate(jp)
    found = _applied_prompt(jp)
    if not found:
        btn = None
        for fr in jp.frames:
            for loc in (fr.get_by_role('button', name=APPLY_BTN), fr.get_by_text(APPLY_BTN)):
                try:
                    if loc.count() and loc.first.is_visible():
                        btn = loc.first
                        break
                except browser.PWError:
                    continue
            if btn:
                break
        if btn is None:
            print('NOT FOUND: no "Apply with autofill" button and no "have you applied" popup on %s' % jp.url[:100])
            metrics.log('jobright_mark', False, host='jobright.ai', detail='no Apply with autofill button')
            sys.exit(1)
        smooth_scroll.bring_into_view(btn)
        btn.click(timeout=5000)
        print('pressed "Apply with autofill"')
        end = time.time() + 15
        while time.time() < end and not found:
            time.sleep(1)
            found = _applied_prompt(jp)
            if not found:  # the popup may wait for the tab to be in front again
                try:
                    sess.activate(jp)
                except browser.PWError:
                    pass
    for inf, pg in sess.tabs():  # tabs the press opened (the employer page again): not needed
        if id(pg) not in before:
            try:
                sess.close_tab(pg)
                print('closed the tab the button opened')
            except browser.PWError:
                pass
    if not found:
        shot = os.path.join(config.SCRATCH, 'jobright_mark.png')
        try:
            os.makedirs(os.path.dirname(shot), exist_ok=True)
            sess.activate(jp)
            jp.screenshot(path=shot)
        except browser.PWError:
            shot = '-'
        print('NOT FOUND: no "have you applied" popup within 15 s (screenshot %s)' % shot)
        metrics.log('jobright_mark', False, host='jobright.ai', detail='no applied popup after Apply with autofill')
        sys.exit(1)
    q, yes = found
    sess.activate(jp)
    asked = ' '.join(q.inner_text(timeout=2000).split())[:100]
    yes.click(timeout=5000)
    time.sleep(1.5)
    if _applied_prompt(jp):
        print('FAILED: the popup is still open after clicking Yes: %r' % asked)
        metrics.log('jobright_mark', False, host='jobright.ai', detail='popup stayed after Yes: %s' % asked)
        sys.exit(1)
    print('answered Yes to %r; popup closed' % asked)
    metrics.log('jobright_mark', True, host='jobright.ai', detail='answered Yes to: %s' % asked)


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--tab', default=None, help='tab index from `tabs`, or a tab id')
    target = argparse.ArgumentParser(add_help=False, parents=[common])
    target.add_argument('--ref', help='ref printed by cdp_dom.py --refs (eN, or fK:eN in iframe K); names one element')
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
    sub.add_parser('reload', parents=[common]).set_defaults(fn=cmd_reload)
    p = sub.add_parser('click', parents=[target]); p.add_argument('--xy', type=int, nargs=2)
    p.add_argument('--deny', help='regex: refuse (exit 3, nothing clicked) when the target\'s text matches it')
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
    p = sub.add_parser('upload', parents=[common]); p.add_argument('--sel'); p.add_argument('--ref'); p.add_argument('--file', required=True)
    p.add_argument('--nth', type=int, default=0); p.set_defaults(fn=cmd_upload)
    p = sub.add_parser('dropdown', parents=[target]); p.add_argument('--value'); p.add_argument('--list', action='store_true', help='only open the list and print its options'); p.add_argument('--json', action='store_true', help='with --list: print the options as one JSON line'); p.set_defaults(fn=cmd_dropdown)
    p = sub.add_parser('cookies', parents=[common]); p.add_argument('--clear', dest='site', required=True, metavar='DOMAIN'); p.set_defaults(fn=cmd_cookies)
    p = sub.add_parser('shot', parents=[common]); p.add_argument('path', nargs='?'); p.add_argument('--full', action='store_true'); p.set_defaults(fn=cmd_shot)
    p = sub.add_parser('look', parents=[common]); p.add_argument('path', nargs='?'); p.set_defaults(fn=cmd_look)
    p = sub.add_parser('at', parents=[common]); p.add_argument('--xy', type=int, nargs=2, required=True); p.set_defaults(fn=cmd_at)
    sub.add_parser('focus', parents=[common]).set_defaults(fn=cmd_focus)
    p = sub.add_parser('type-text', parents=[common]); p.add_argument('--value', required=True); p.set_defaults(fn=cmd_type_text)
    p = sub.add_parser('has-link', parents=[common]); p.add_argument('url'); p.set_defaults(fn=cmd_has_link)
    p = sub.add_parser('wait', parents=[common]); p.add_argument('--text'); p.add_argument('--sel')
    p.add_argument('--seconds', type=float); p.add_argument('--timeout', type=float, default=15); p.set_defaults(fn=cmd_wait)
    p = sub.add_parser('jobright-applied', parents=[common]); p.set_defaults(fn=cmd_jobright_applied)
    p = sub.add_parser('jobright-check', parents=[common]); p.set_defaults(fn=cmd_jobright_check)
    return ap


GUARDED = ('click', 'type', 'check', 'select', 'dropdown', 'upload', 'key', 'type-text')
SIG_JS = """() => { const f = [...document.querySelectorAll('input,select,textarea')];
  return [location.href, document.body ? document.body.innerText.length : 0, f.map((x, i) => (x.checked || x.value) ? i : '').join(','),
          document.querySelectorAll('[aria-checked=true],[aria-pressed=true],[aria-selected=true],[aria-expanded=true]').length].join('|'); }"""


def page_sig(sess, args):
    """A cheap fingerprint of the page (url, text length, which fields hold a value, open/selected widgets) over every frame."""
    try:
        page = sess.pick(args.tab)[1]
        parts = []
        for fr in page.frames:
            try:
                parts.append(fr.evaluate(SIG_JS))
            except browser.PWError:
                pass
        return '#'.join(parts)
    except Exception:
        return None


def repeat_warning(sess, argv, args, before):
    """Print a WARNING when this is the 3rd identical guarded action in a row and the two before it changed nothing.
    The history lives on the daemon's session. Returns the history entry to complete once the command ends."""
    entry = {'key': tuple(a for i, a in enumerate(argv) if a != '--tab' and (i == 0 or argv[i - 1] != '--tab')), 'before': before, 'after': None}
    hist = getattr(sess, 'act_history', None)
    if hist is None:
        hist = sess.act_history = []
    last = hist[-2:]
    if before and len(last) == 2 and all(h['key'] == entry['key'] and h['before'] == h['after'] == before for h in last):
        print('WARNING: same action 3 times with no change on the page; run cdp_dom.py and pick another control or approach')
    hist.append(entry)
    del hist[:-6]
    return entry


def run(sess, argv):
    """Run one command in an attached session (called by the browser daemon). Returns the exit code."""
    args = parser().parse_args(argv)
    entry = repeat_warning(sess, argv, args, page_sig(sess, args)) if args.cmd in GUARDED else None
    try:
        code = args.fn(sess, args)
    except browser.PWError as e:
        print('ERROR: %s' % short(e))
        return 1
    except RefGone as e:
        print('ERROR: ref %s is gone (the page changed); run cdp_dom.py --refs again' % e.ref)
        return 2
    except RuntimeError as e:
        print('ERROR: %s' % e)
        return 1
    finally:
        if entry:
            entry['after'] = page_sig(sess, args)
        while HANDLES:
            try:
                HANDLES.pop().dispose()
            except Exception:
                pass
    return code or 0


def main():
    argv = sys.argv[1:]
    for i, a in enumerate(argv[:-1]):  # the daemon runs elsewhere: hand it absolute paths
        if a == '--file':
            argv[i + 1] = os.path.abspath(argv[i + 1])
    if len(argv) >= 2 and argv[0] == 'shot' and not argv[1].startswith('-'):
        argv[1] = os.path.abspath(argv[1])
        # screenshots never land in the repo itself: anything aimed inside job-apps goes to the gitignored debug_images/
        repo = config.REPO
        dbg = os.path.join(repo, 'debug_images')
        if argv[1].startswith(repo + os.sep) and not argv[1].startswith(dbg + os.sep):
            os.makedirs(dbg, exist_ok=True)
            argv[1] = os.path.join(dbg, os.path.basename(argv[1]))
    code, out = browser.dispatch('cdp_act', argv)
    sys.stdout.write(out)
    sys.exit(code)


if __name__ == '__main__':
    main()
