#!/usr/bin/env python3
"""READ-ONLY DOM inspector for the agent Chrome (see browser.py). It never clicks, types, scrolls or navigates.

Usage:
  cdp_dom.py [--tab N]  report on the visible tab (or tab N / tab id): url, title, scroll state, EVERY visible clickable
                        element (links, buttons, custom button elements; no keyword filter, YOU decide which one is the
                        apply or next control), form fields
  cdp_dom.py --text     also print the first 3000 characters of the page text (eligibility wording)
  cdp_dom.py --tabs     list all open tabs (title and url)

Every frame is read, cross-origin iframes included; their items are tagged [in iframe <host>] and work with
cdp_act.py directly. Button x,y are viewport coordinates (the same ones `cdp_act.py click --xy` takes);
scroll_needed_px is how far to scroll down (negative = up) to bring the button to mid screen.
Field values are never printed, only whether a field is filled.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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


def inspect(page):
    """Run dom.js in every visible frame. Returns (top info, buttons, fields, unreadable frame urls, frames read)."""
    top_h = page.evaluate('innerHeight')
    info, buttons, fields, unreadable, nested = None, [], [], [], 0
    for fr in page.frames:
        off = frame_offset(fr)
        if off is None:
            continue
        try:
            r = fr.evaluate(JS, off + [top_h])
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
    return info, buttons[:120], fields[:120], unreadable[:10], nested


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
    info, buttons, fields, unreadable, nested = inspect(page)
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
    if nested:
        print('NOTE: %d iframe(s) were read; their items are tagged [in iframe <host>]' % nested)
    if unreadable:
        print('IFRAMES (could not be read): ' + ' ; '.join(unreadable))
    if '--text' in argv:
        print('PAGE TEXT:')
        print(page.evaluate('() => document.body ? document.body.innerText.slice(0, 3000) : ""'))

    return 0

if __name__ == '__main__':
    browser.main_for('cdp_dom')
