#!/usr/bin/env python3
"""Try to click the "Autofill" button of the Simplify add-on in the agent browser (see browser.py).

  simplify_autofill.py [--tab N] [--wait 30] [--done-timeout 90] [--no-wait-done] [--dry-run] [--js-click]

Simplify injects its panel into the page inside a closed shadow root (or an add-on iframe). Page scripts cannot
see into a closed shadow root, but the locators of the patched Firefox can (invisible_playwright resolves them
with a privileged principal), so the button is found with ordinary Playwright locators in every frame and clicked
with real mouse input. If that click is not possible, or --js-click is given, element.click() is used.

Exit code 0 = a click was sent (or the panel already reports "Autofill complete" on this page), 1 = button not found (add-on missing, not signed in, panel closed,
or no fillable form on the page), 2 = error, 3 = clicked but Simplify did not report "Autofill complete"
within --done-timeout. After the click the script waits until the panel says "Autofill complete" and prints
the Required / Optional counts it shows (use --no-wait-done to return right after the click).
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser  # noqa: E402
import metrics  # noqa: E402

# The action button reads "Autofill this page" / "Autofill application"; a bare "Autofill" is the panel's tab, never clicked.
ACTION = re.compile(r'^\W*auto[\s-]?fill\s+(this\s+)?(page|application|job|form)\W*$', re.I)
STATUS = re.compile(r'autofill complete|(required|optional)\s*\(\s*\d+ of \d+ filled\)', re.I)


def candidates(page):
    """Visible action buttons in every frame: [(frame, locator, text)], real buttons first, document order."""
    found = []
    for fr in page.frames:
        for rank, loc in ((0, fr.get_by_role('button', name=ACTION)), (1, fr.get_by_text(ACTION))):
            try:
                n = loc.count()
            except browser.PWError:
                continue
            for i in range(min(n, 5)):
                el = loc.nth(i)
                try:
                    if el.is_visible():
                        found.append((rank, fr, el, ' '.join(el.inner_text(timeout=2000).split())))
                except browser.PWError:
                    continue
    found.sort(key=lambda t: t[0])
    return [(fr, el, txt) for _, fr, el, txt in found]


def click_el(el, js_click):
    if not js_click:
        try:
            el.scroll_into_view_if_needed(timeout=3000)
            el.click(timeout=5000)
            return 'mouse click'
        except browser.PWError as e:
            print('note: mouse click not possible (%s); using element.click()' % browser.short(e))
    el.evaluate('e => e.click()')
    return 'element.click()'


def panel_text(page):
    """The text of the panel's status lines ("Autofill complete", "Required (11 of 14 filled)"), from every frame."""
    parts = []
    for fr in page.frames:
        try:
            parts += fr.get_by_text(STATUS).all_inner_texts()
        except browser.PWError:
            continue
    return ' '.join(parts)


def wait_done(page, timeout):
    """Poll the Simplify panel until it reports completion. Returns the summary string or None."""
    time.sleep(1.5)  # let a stale result from an earlier run clear
    deadline = time.time() + timeout
    while True:
        res = summary(panel_text(page))
        if res or time.time() >= deadline:
            return res  # the last read happens at or after the deadline, so a late finish still counts
        time.sleep(1)


def summary(txt):
    """'Autofill complete. Required 11/14 ...' if the panel text reports completion, else None."""
    if not re.search(r'autofill complete', txt, re.I):
        return None
    out = ['%s %s/%s' % (x.group(1), x.group(2), x.group(3)) for x in re.finditer(r'(Required|Optional)\s*\(\s*(\d+) of (\d+) filled\)', txt, re.I)]
    return 'Autofill complete. ' + ' '.join(out)


def run(sess, argv):
    """Called by the browser daemon. Returns the exit code."""
    ap = argparse.ArgumentParser(prog='simplify_autofill.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tab', default=None, help='tab index from cdp_act.py tabs, or tab id (default: active tab)')
    ap.add_argument('--wait', type=float, default=30, help='seconds to keep looking for the button (default 30)')
    ap.add_argument('--done-timeout', type=float, default=90, help='seconds to wait for "Autofill complete" (default 90)')
    ap.add_argument('--no-wait-done', action='store_true', help='return right after the click')
    ap.add_argument('--dry-run', action='store_true', help='find the button but do not click')
    ap.add_argument('--js-click', action='store_true', help='use element.click() instead of mouse events')
    args = ap.parse_args(argv)
    host = ''
    try:
        tab, page = sess.pick(args.tab)
        host = browser.host_of(tab.get('url', ''))
        print('tab: %s' % tab.get('url', '')[:120])
        deadline = time.time() + args.wait
        while True:
            found = candidates(page)
            if found or time.time() >= deadline:
                break
            time.sleep(1)
        if not found:
            done = summary(panel_text(page))
            if done:  # autofill already ran on this page: the panel swaps its button for the result
                print('already autofilled: the Simplify panel shows "%s". Do not run it again on this page; audit the fields' % done)
                metrics.log('simplify', True, how='already_done', host=host, summary=done[:100])
                return
            print('NOT FOUND: no "Autofill" button in the page, its shadow roots or iframes after %gs. '
                  'Is Simplify installed, signed in, and its panel open on a page with a form?' % args.wait)
            metrics.log('simplify', False, why='button not found', host=host)
            sys.exit(1)
        fr, el, txt = found[0]
        print('found: %r%s (%d candidate%s)' % (txt, ' in iframe' if fr.parent_frame else '', len(found), '' if len(found) == 1 else 's'))
        if args.dry_run:
            return
        print('clicked via ' + click_el(el, args.js_click))
        if args.no_wait_done:
            return
        print('waiting for Simplify to finish...')
        # A click Simplify did not register leaves its button in place: after a while, if the button is still there and
        # nothing reports completion, click it once more (Meta and STERIS finished only after a second click).
        res = wait_done(page, min(20, args.done_timeout))
        if not res and args.done_timeout > 20:
            again = candidates(page)
            if again:
                print('the Autofill button is still there after 20 s; clicked again via ' + click_el(again[0][1], args.js_click))
            res = wait_done(page, args.done_timeout - 20)
        if not res:
            print('TIMEOUT: no "Autofill complete" after %gs; Simplify may still be filling, so wait 15 s and run cdp_dom.py before '
                  'filling anything yourself (never run this script again on the page)' % args.done_timeout)
            metrics.log('simplify', False, why='no Autofill complete before timeout', host=host)
            sys.exit(3)
        print(res)
        metrics.log('simplify', True, host=host, summary=str(res)[:100])
    except SystemExit:
        raise
    except Exception as e:
        print('ERROR: %s' % browser.short(e))
        metrics.log('simplify', False, why='error: %s' % browser.short(e), host=host)
        sys.exit(2)


if __name__ == '__main__':
    browser.main_for('simplify_autofill')
