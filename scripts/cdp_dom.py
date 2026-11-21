#!/usr/bin/env python3
"""READ-ONLY DOM inspector for the agent browser (see browser.py). It never clicks, types, scrolls or navigates.

Usage:
  cdp_dom.py [--tab N]  report on the active tab (or tab N / tab id): url, title, scroll state, EVERY visible clickable
                        element (links, buttons, custom button elements; no keyword filter, YOU decide which one is the
                        apply or next control), form fields
  cdp_dom.py --text [--text-limit N]   also print the page text (eligibility wording, confirmation or error messages),
                        every frame's text included, up to N characters per frame (default 8000)
  cdp_dom.py --tabs     list all open tabs (title and url)
  cdp_dom.py --answers  also print each field's question and the value it SHOWS (whoever filled it), and save them to the
                        listing's answers file for review (answers.py). Run it on every form page before Next or Submit.
                        Passwords, codes and ID numbers are never read or saved.

Every frame is read, cross-origin iframes included; their items are tagged [in iframe <host>] and work with
cdp_act.py directly. Button x,y are viewport coordinates (the same ones `cdp_act.py click --xy` takes);
scroll_needed_px is how far to scroll down (negative = up) to bring the button to mid screen.
Field values are never printed (except with --answers), only whether a field is filled.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import answers  # noqa: E402
import browser  # noqa: E402

JS = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dom.js'), encoding='utf-8').read()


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


def inspect(page, mode=''):
    """Run dom.js in every visible frame. Returns (top info, buttons, fields, unreadable frame urls, frames read,
    choice rows, error messages, [(frame tag, text)])."""
    top_h = page.evaluate('innerHeight')
    info, buttons, fields, unreadable, nested = None, [], [], [], 0
    choices, errors, texts = [], [], []
    page_answers = []
    for fr in page.frames:
        off = frame_offset(fr)
        if off is None:
            continue
        try:
            r = fr.evaluate(JS, off + [top_h, mode])
        except Exception:
            if fr.url and not fr.url.startswith('about:'):
                unreadable.append(fr.url[:160])
            continue
        tag = ''
        if fr.parent_frame is not None:
            nested += 1
            tag = ' [in iframe %s]' % (browser.host_of(fr.url) or 'srcdoc')
        else:
            info = r
        for b in r['buttons']:
            b['text'] += tag
            buttons.append(b)
        for f in r['fields']:
            f['label'] += tag
            fields.append(f)
        for c in r.get('choices') or []:
            c['question'] += tag
            choices.append(c)
        errors += [e + tag for e in r.get('errors') or []]
        for a in r.get('answers') or []:
            a['value'] = answers.masked(a['label'], a['value'])
            a['label'] += tag
            page_answers.append(a)
        if (r.get('text') or '').strip():
            texts.append((tag.strip() or '[top page]', r['text']))
    inspect.answers = page_answers
    return info, buttons[:120], fields[:120], unreadable[:10], nested, choices[:60], errors[:30], texts


def run(sess, argv):
    """Called by the browser daemon. Returns the exit code."""
    tab = argv[argv.index('--tab') + 1] if '--tab' in argv else None
    if '--tabs' in argv:
        for i, (t, p) in enumerate(sess.tabs()):
            print(i, '|', t['title'][:70], '|', t['url'][:120])
        if argv == ['--tabs']:
            return 0
    try:
        _, page = sess.pick(tab)
    except RuntimeError as e:
        print('ERROR: %s' % e)
        return 2
    info, buttons, fields, unreadable, nested, choices, errors, texts = inspect(page, 'answers' if '--answers' in argv else '')
    if info is None:
        print('ERROR: could not read the page (still loading or crashed)')
        return 2
    print('URL: ' + info['url'])
    print('TITLE: ' + info['title'])
    print('READY: %s  scrollY=%d  page_height=%d  viewport_height=%d  at_bottom=%s' % (
        info['ready'], info['scrollY'], info['page_height'], info['viewport_height'], info['at_bottom']))
    print('CLICKABLE ELEMENTS (text | tag | in_viewport | disabled | x,y | scroll_needed_px | href), all visible ones, unfiltered:')
    for b in buttons:
        print('  %s | %s | %s | %s | %d,%d | %d | %s' % (b['text'], b['tag'], b['in_viewport'], b['disabled'], b['x'], b['y'], b['scroll_needed_px'], b['href']))
    if not buttons:
        print('  (none found)')
    print('FIELDS (label | type | required | filled):')
    for f in fields:
        print('  %s | %s | %s | %s' % (f['label'], f['type'], f['required'], f['filled']))
    if not fields:
        print('  (none)')
    if choices:
        print('CHOICE BUTTONS (question | options; [SELECTED] = chosen, [?] = the page shows no selected state, confirm with a screenshot):')
        for c in choices:
            print('  %s | %s' % (c['question'], c['options']))
    if errors:
        print('ERROR / VALIDATION MESSAGES SHOWN:')
        for e in errors:
            print('  ' + e)
    if nested:
        print('NOTE: %d iframe(s) were read; their items are tagged [in iframe <host>]' % nested)
    if unreadable:
        print('IFRAMES (could not be read): ' + ' ; '.join(unreadable))
    if '--answers' in argv:
        got = inspect.answers
        print('ANSWERS SHOWN ON THIS PAGE (* = required; saved for review):')
        for a in got:
            print('  %s%s = %r' % ('*' if a['required'] else ' ', a['label'], a['value']))
        if not got:
            print('  (no fields)')
        answers.log('snapshot', url=info['url'][:300], title=info['title'][:120], host=browser.host_of(info['url']),
                    fields=[{k: a[k] for k in ('label', 'value', 'required', 'type')} for a in got])
    if '--text' in argv:
        lim = int(argv[argv.index('--text-limit') + 1]) if '--text-limit' in argv else 8000
        for tag, txt in texts:
            print('PAGE TEXT %s%s:' % (tag, '' if len(txt) <= lim else ' (first %d of %d characters; --text-limit N for more)' % (lim, len(txt))))
            print(txt[:lim])

    return 0

if __name__ == '__main__':
    browser.main_for('cdp_dom')
