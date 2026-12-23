#!/usr/bin/env python3
"""READ-ONLY DOM inspector for the agent browser (see browser.py). It never clicks, types, scrolls or navigates.

Usage:
  cdp_dom.py [--tab N]  report on the active tab (or tab N / tab id): url, title, scroll state, EVERY visible clickable
                        element (links, buttons, custom button elements; no keyword filter, YOU decide which one is the
                        apply or next control), FIELDS (label | type | required | filled), CHOICE BUTTONS (Yes/No rows)
  cdp_dom.py --refs     the same page with a ref on every element: QUESTIONS (every form question with its control and
                        options) and CLICKABLE ELEMENTS (action controls only; the other links are counted in one line)
  cdp_dom.py --refs --all   also list every other visible link/clickable (default: only buttons, button-like elements
                        and anything in a form, dialog or main area)
  cdp_dom.py --refs --full  --all, plus OTHER INTERACTIVE ELEMENTS: visible elements the page makes clickable that the
                        lists above miss (custom widgets); use when a field or option is missing from the normal read
  cdp_dom.py --text [--text-limit N]   also print the page text (eligibility wording, confirmation or error messages),
                        every frame's text included, up to N characters per frame (default 8000)
  cdp_dom.py --tabs     list all open tabs (title and url)
  cdp_dom.py --answers  also print each field's question and the value it SHOWS (whoever filled it), and save them to the
                        listing's answers file for review (answers.py). Run it on every form page before Next or Submit.
                        Passwords, codes and ID numbers are never read or saved.
  cdp_dom.py --no-save  with --answers: do not save the snapshot (use it for reads between actions; the last
                        read before leaving the page is the one to save)
  cdp_dom.py --json [--answers]   one JSON object instead of text:
                        {url, title, questions: [{ref, label, type, required, filled, invalid, trap (only when true),
                        multiple (native select), popup (inside an open popup), value (only with --answers; a file question shows its file name),
                        options: [{ref, text, selected}]}], actions: [{ref, text, tag, disabled, in_viewport}],
                        errors: [...], captcha: [{state, vendor, host}]}; a failure prints {"error": "..."} and exits 2.
                        Question types include text, textarea, checkbox, radio, file, select (native; its options are
                        listed, no ref needed), dropdown (a button that opens a list) and combobox (a typed, searchable list).

Refs (--refs and --json; plain output has none): every listed element carries a stable ref (attribute
data-agent-ref, set in every mode) that cdp_act.py takes as `--ref`.
Top-frame refs are `eN`; an element in an iframe is `f<K>:eN`, K = the frame's index in the page's frame list
(the top frame is 0). Refs stay the same across inspections while the element lives; after the page changes, a
ref that no longer exists gives "ref ... is gone" and the page must be inspected again.
A question's own ref is `-` (empty in JSON) when it is a group of options (radios, a checkbox group, a Yes/No
button row): pick an option by its ref. [SELECTED] marks the chosen option, [?] = the page shows no selected state.

Every frame is read, cross-origin iframes included; their items are tagged [in iframe <host>]. Button x,y are
viewport coordinates (the same ones `cdp_act.py click --xy` takes); scroll_needed_px is how far to scroll down
(negative = up) to bring the button to mid screen. Field values are never printed (except with --answers).

CAPTCHA section (frames of CAPTCHA services, matched by URL): SHOWN = on screen now, and a screenshot of the page is
saved into the current attempt's folder (captcha_<time>.png, at most 6 per listing); `not shown` = invisible mode or
parked off the page, and those frames' contents are left out of the lists (their hidden text, such as 'Please try
again', used to be read as a challenge); UNKNOWN = the check failed, a screenshot is saved to decide by.
"""
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import answers  # noqa: E402
import browser  # noqa: E402


def _read_js(name):
    with open(config.script(name), encoding='utf-8') as f:
        return f.read()


# dom.js with the shared ref function (ref.js, without its comment lines) pasted in
REF_JS = ''.join(l for l in _read_js('ref.js').splitlines(True) if not l.startswith('//')).strip()
JS = _read_js('dom.js').replace('__REF_OF__', REF_JS)


def frame_offset(fr):
    """[x, y] of a frame's viewport in the top viewport, or None if the frame is not visible."""
    if fr.parent_frame is None:
        return [0, 0]
    try:
        box = fr.frame_element().bounding_box()
    except Exception:
        return None
    if not box or box['width'] <= 2 or box['height'] <= 2:
        return None
    return [box['x'], box['y']]


CAPTCHA_URL = re.compile(r'captcha|challenges\.cloudflare\.com|arkoselabs|funcaptcha|geetest', re.I)
VENDORS = [('hcaptcha', 'hCaptcha'), ('recaptcha', 'reCAPTCHA'), ('captcha-delivery', 'DataDome'),
           ('cloudflare', 'Cloudflare Turnstile'), ('arkose', 'Arkose'), ('funcaptcha', 'Arkose'), ('geetest', 'GeeTest')]
MAX_SHOTS = 6  # CAPTCHA screenshots kept per attempt


def vendor(url):
    u = url.lower()
    return next((name for key, name in VENDORS if key in u), 'CAPTCHA')


def captcha_state(fr):
    """For a frame whose URL belongs to a CAPTCHA service: 'shown' when a person would see it on the page,
    'badge' for an invisible-mode CAPTCHA's frame (it only challenges after a submit, often not at all),
    'hidden' when it is off the page, transparent, hidden or tiny (invisible CAPTCHAs park their challenge frame
    far off-screen until they need it), 'unknown' when the check itself failed. Returns (state, box).
    Not a CAPTCHA frame: (None, None)."""
    if fr.parent_frame is None or not CAPTCHA_URL.search(fr.url or ''):
        return None, None
    try:
        el = fr.frame_element()
        box = el.bounding_box()
        seen = el.evaluate(
            '''e => { for (; e && e.nodeType === 1; e = e.parentElement) {
                        const s = getComputedStyle(e);
                        if (s.visibility === 'hidden' || s.display === 'none' || parseFloat(s.opacity) < 0.05) return false; }
                      return true; }''')
        sx, sy = fr.page.evaluate('[scrollX, scrollY]')
    except Exception as e:
        return 'unknown', {'error': str(e)[:160]}
    if 'invisible' in (fr.url or '').lower():
        return 'badge', box
    if not seen or not box or box['width'] < 30 or box['height'] < 30:
        return 'hidden', box
    if box['x'] + sx + box['width'] <= 0 or box['y'] + sy + box['height'] <= 0:  # left of or above the document
        return 'hidden', box
    return 'shown', box


def captcha_shot(page):
    """Screenshot of a shown CAPTCHA into the current attempt's folder (at most MAX_SHOTS). Returns the path or a note."""
    try:
        import attempt
        aid = attempt.current_id()
        if not aid:
            return 'no screenshot (no listing started)'
        d = attempt.folder(aid)
        os.makedirs(d, exist_ok=True)
        if len(glob.glob(os.path.join(d, 'captcha_*.png'))) >= MAX_SHOTS:
            return 'no screenshot (%d already saved for this listing)' % MAX_SHOTS
        path = os.path.join(d, 'captcha_%s.png' % time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()))
        page.screenshot(path=path, timeout=15000)
        return 'screenshot saved: ' + path
    except Exception as e:
        return 'screenshot failed: %s' % str(e)[:120]


def ref_in(k, ref):
    """A ref as the agent sees it: plain eN in the top frame, f<K>:eN in frame K."""
    return ref if not k or not ref else 'f%d:%s' % (k, ref)


def inspect(page, mode='', level=''):
    """Run dom.js in every visible frame (level: '', 'all', 'full' or 'plain', as dom.js reads it). Returns a dict:
    info (top frame), actions, others (custom widgets, --full only), questions, hidden (count of clickables left out),
    unreadable (frame urls), nested (frames read), errors, texts [(frame tag, text)], answers, captchas.
    The contents of hidden or invisible-mode CAPTCHA frames are left out, since nothing in them is on screen.
    Every element has `frame` (the text tag for iframes) and its ref already carries the frame prefix."""
    top_h = page.evaluate('innerHeight')
    out = {'info': None, 'actions': [], 'others': [], 'questions': [], 'hidden': 0, 'unreadable': [], 'nested': 0, 'errors': [],
           'texts': [], 'answers': [], 'captchas': []}
    for k, fr in enumerate(page.frames):
        state, box = captcha_state(fr)
        if state:
            out['captchas'].append({'state': state, 'vendor': vendor(fr.url), 'host': browser.host_of(fr.url),
                                    'box': box})
            if state in ('hidden', 'badge'):
                continue
        off = frame_offset(fr)
        if off is None:
            continue
        try:
            r = fr.evaluate(JS, off + [top_h, mode, level])
        except Exception:
            if fr.url and not fr.url.startswith('about:'):
                out['unreadable'].append(fr.url[:160])
            continue
        tag = ''
        if fr.parent_frame is not None:
            out['nested'] += 1
            tag = ' [in iframe %s]' % (browser.host_of(fr.url) or 'srcdoc')
        else:
            out['info'] = r
        out['hidden'] += r.get('hidden') or 0
        for key, items in (('actions', r.get('buttons')), ('others', r.get('others'))):
            for b in items or []:
                b['ref'] = ref_in(k, b['ref'])
                b['frame'] = tag
                out[key].append(b)
        for q in r.get('questions') or []:
            q['ref'] = ref_in(k, q['ref'])
            for o in q['options']:
                o['ref'] = ref_in(k, o['ref'])
            if q.get('value') is not None:
                q['value'] = answers.masked(q['label'], q['value'])
            q['frame'] = tag
            out['questions'].append(q)
        out['errors'] += [e + tag for e in r.get('errors') or []]
        for a in r.get('answers') or []:
            a['value'] = answers.masked(a['label'], a['value'])
            a['label'] += tag
            out['answers'].append(a)
        if (r.get('text') or '').strip():
            out['texts'].append((tag.strip() or '[top page]', r['text']))
    out['actions'] = out['actions'][:120]
    out['others'] = out['others'][:150]
    out['questions'] = out['questions'][:120]
    out['errors'] = out['errors'][:30]
    out['unreadable'] = out['unreadable'][:10]
    return out


MAX_TEXT_OPTIONS = 25  # options of one question printed in the text view


def question_lines(q, with_values):
    """Text lines of one question: its row, then one row per option."""
    label = q['label'] + (' [in popup]' if q.get('popup') else '') + (' [INVALID]' if q['invalid'] else '') + q['frame']
    row = '  %s | %s | %s | required=%s | filled=%s' % (q['ref'] or '-', label, q['type'], q['required'], q['filled'])
    if with_values and q.get('value') is not None:
        row += ' | value=%r' % q['value']
    lines = [row]
    for o in q['options'][:MAX_TEXT_OPTIONS]:
        mark = ' [SELECTED]' if o['selected'] else ' [?]' if o['selected'] is None else ''
        lines.append('      %s | %s%s' % (o['ref'] or '-', o['text'], mark))
    if len(q['options']) > MAX_TEXT_OPTIONS:
        lines.append('      ... %d more options (--json lists all)' % (len(q['options']) - MAX_TEXT_OPTIONS))
    return lines


def as_json(r, with_values):
    """The page as the JSON object documented at the top of this file."""
    info = r['info']
    questions = []
    for q in r['questions']:
        d = {'ref': q['ref'], 'label': q['label'], 'type': q['type'], 'required': q['required'],
             'filled': q['filled'], 'invalid': q['invalid']}
        if with_values and q.get('value') is not None:
            d['value'] = q['value']
        d['options'] = [{'ref': o['ref'], 'text': o['text'], 'selected': o['selected']} for o in q['options']]
        for k in ('trap', 'multiple', 'popup'):
            if q.get(k):
                d[k] = True
        questions.append(d)
    actions = [{'ref': b['ref'], 'text': b['text'], 'tag': b['tag'], 'disabled': b['disabled'],
                'in_viewport': b['in_viewport']} for b in r['actions']]
    others = [{'ref': o['ref'], 'text': o['text'], 'role': o['role'], 'state': o['state'], 'in_viewport': o['in_viewport'],
               'x': o['x'], 'y': o['y']} for o in r['others']]
    captcha = [{'state': c['state'], 'vendor': c['vendor'], 'host': c['host']} for c in r['captchas']]
    res = {'url': info['url'], 'title': info['title'], 'questions': questions, 'actions': actions,
           'errors': r['errors'], 'captcha': captcha}
    if others:  # present only with --full
        res['others'] = others
    return res


def run(sess, argv):
    """Called by the browser daemon. Returns the exit code."""
    tab = argv[argv.index('--tab') + 1] if '--tab' in argv else None
    as_text = '--json' not in argv

    def fail(msg):
        print('ERROR: ' + msg if as_text else json.dumps({'error': msg}))
        return 2
    if '--tabs' in argv:
        for i, (t, p) in enumerate(sess.tabs()):
            print(i, '|', t['title'][:70], '|', t['url'][:120])
        if argv == ['--tabs']:
            return 0
    try:
        _, page = sess.pick(tab)
    except RuntimeError as e:
        return fail(str(e))
    with_values = '--answers' in argv
    plain = as_text and '--refs' not in argv
    level = 'plain' if plain else 'full' if '--full' in argv else 'all' if '--all' in argv else ''
    r = inspect(page, 'answers' if with_values else '', level)
    info = r['info']
    if info is None:
        return fail('could not read the page (still loading or crashed)')
    if with_values and '--no-save' not in argv:
        answers.log('snapshot', url=info['url'][:300], title=info['title'][:120], host=browser.host_of(info['url']),
                    fields=[{k: a[k] for k in ('label', 'value', 'required', 'type')} for a in r['answers']])
    if not as_text:
        print(json.dumps(as_json(r, with_values), ensure_ascii=False))
        return 0
    print('URL: ' + info['url'])
    print('TITLE: ' + info['title'])
    print('READY: %s  scrollY=%d  page_height=%d  viewport_height=%d  at_bottom=%s' % (
        info['ready'], info['scrollY'], info['page_height'], info['viewport_height'], info['at_bottom']))
    if plain:
        print_plain(r)
    else:
        print_refs(r, with_values)
    print_rest(page, r, with_values, argv, info)
    return 0


def print_plain(r):
    """The plain report: every clickable, then FIELDS and CHOICE BUTTONS."""
    print('CLICKABLE ELEMENTS (text | tag | in_viewport | disabled | x,y | scroll_needed_px | href), all visible ones, unfiltered:')
    for b in r['actions']:
        print('  %s%s | %s | %s | %s | %d,%d | %d | %s' % (b['text'], b['frame'], b['tag'], b['in_viewport'], b['disabled'], b['x'], b['y'], b['scroll_needed_px'], b['href']))
    if not r['actions']:
        print('  (none found)')
    print('FIELDS (label | type | required | filled):')
    rows = [q for q in r['questions'] if q['type'] != 'buttons']
    for q in rows:
        label = q['label'] + (' [in popup]' if q.get('popup') else '') + (' [INVALID]' if q['invalid'] else '') + q['frame']
        typ = ('select-multiple' if q.get('multiple') else 'select-one') if q['type'] == 'select' else q['type']
        print('  %s | %s | %s | %s' % (label, typ, q['required'], q['filled']))
    if not rows:
        print('  (none)')
    choices = [q for q in r['questions'] if q['type'] == 'buttons']
    if choices:
        print('CHOICE BUTTONS (question | options; [SELECTED] = chosen, [?] = the page shows no selected state, confirm with a screenshot):')
        for q in choices:
            print('  %s%s | %s' % (q['label'], q['frame'], ' / '.join(
                o['text'] + (' [SELECTED]' if o['selected'] else ' [?]' if o['selected'] is None else '') for o in q['options'])))


def print_refs(r, with_values):
    """The --refs report: QUESTIONS with refs, then the action controls."""
    print('QUESTIONS (ref | question | type | required | filled%s; options indented below; a `-` ref = pick an option by its ref; '
          '[SELECTED] = chosen, [?] = the page shows no selected state, confirm with a screenshot; cdp_act.py takes --ref):'
          % (' | value' if with_values else ''))
    for q in r['questions']:
        for line in question_lines(q, with_values):
            print(line)
    if not r['questions']:
        print('  (none)')
    print('CLICKABLE ELEMENTS (ref | text | tag | in_viewport | disabled | x,y | scroll_needed_px | href):')
    for b in r['actions']:
        print('  %s | %s%s | %s | %s | %s | %d,%d | %d | %s' % (b['ref'], b['text'], b['frame'], b['tag'], b['in_viewport'], b['disabled'], b['x'], b['y'], b['scroll_needed_px'], b['href']))
    if not r['actions']:
        print('  (none found)')
    if r['hidden']:
        print('  +%d other links/clickables hidden (--refs --all to list)' % r['hidden'])
    if r['others']:
        print('OTHER INTERACTIVE ELEMENTS (ref | text | role | state | in_viewport | x,y; custom widgets the lists above miss):')
        for o in r['others']:
            print('  %s | %s%s | %s | %s | %s | %d,%d' % (o['ref'], o['text'], o['frame'], o['role'], o['state'] or '-', o['in_viewport'], o['x'], o['y']))


def print_rest(page, r, with_values, argv, info):
    """The sections both reports share: errors, CAPTCHA, iframe notes, answers, page text."""
    refs = '--refs' in argv
    if r['errors']:
        print('ERROR / VALIDATION MESSAGES SHOWN:')
        for e in r['errors']:
            print('  ' + e)
    captchas = r['captchas']
    if captchas:
        shown = [c for c in captchas if c['state'] == 'shown']
        print('CAPTCHA:')
        for c in shown:
            b = c['box']
            print('  SHOWN: %s, %dx%d at %d,%d [%s] - on screen now (it may already be passed, e.g. a ticked box): follow the CAPTCHA rule' % (
                c['vendor'], b['width'], b['height'], b['x'], b['y'], c['host']))
        for c in captchas:
            if c['state'] == 'unknown':
                print('  UNKNOWN: %s frame [%s]; could not tell whether it is on screen (%s). Look at a screenshot: '
                      'a challenge you can see is SHOWN, anything else is not a stop.' % (c['vendor'], c['host'], c['box'].get('error')))
        if shown or any(c['state'] == 'unknown' for c in captchas):
            print('  ' + captcha_shot(page))
        quiet = sorted({c['vendor'] for c in captchas if c['state'] in ('hidden', 'badge')}
                       - {c['vendor'] for c in captchas if c['state'] in ('shown', 'unknown')})
        for v in quiet:
            print('  not shown: %s is on the page but shows no challenge (invisible mode, or parked off-screen); its '
                  'frames are left out above. Not a stop: carry on; it may show a challenge after Next or Submit.' % v)
    if r['nested']:
        print('NOTE: %d iframe(s) were read; their items are tagged [in iframe <host>]%s' % (
            r['nested'], ' and their refs start with f<K>:' if refs else ''))
    if r['unreadable']:
        print('IFRAMES (could not be read): ' + ' ; '.join(r['unreadable']))
    if with_values:
        print('ANSWERS SHOWN ON THIS PAGE (* = required; saved for review):')
        for a in r['answers']:
            print('  %s%s = %r' % ('*' if a['required'] else ' ', a['label'], a['value']))
        if not r['answers']:
            print('  (no fields)')
    if '--text' in argv:
        lim = int(argv[argv.index('--text-limit') + 1]) if '--text-limit' in argv else 8000
        for tag, txt in r['texts']:
            print('PAGE TEXT %s%s:' % (tag, '' if len(txt) <= lim else ' (first %d of %d characters; --text-limit N for more)' % (lim, len(txt))))
            print(txt[:lim])

    return 0

if __name__ == '__main__':
    browser.main_for('cdp_dom')
