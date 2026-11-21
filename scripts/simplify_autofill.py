#!/usr/bin/env python3
"""Try to click the "Autofill" button of the Simplify extension in the agent Chrome (see browser.py).

  simplify_autofill.py [--tab N] [--wait 30] [--done-timeout 90] [--no-wait-done] [--dry-run] [--js-click]

Simplify injects its panel into the page (a shadow root or an extension iframe), so the button is
searched with the raw CDP DOM domain in "pierce" mode (browser.cdp), which sees closed shadow roots and
iframe documents; Playwright's own locators cannot see closed shadow roots.
The button is scrolled into view and clicked with real mouse events at its centre (frame offsets are
added for iframes). If the box cannot be computed, or --js-click is given, element.click() is used.

Exit code 0 = a click was sent (or the panel already reports "Autofill complete" on this page), 1 = button not found (extension missing, not signed in, panel closed,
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

# Button labels seen on Simplify: "Autofill", "Autofill this page", "Autofill application".
LABEL = re.compile(r'^\W*auto[\s-]?fill(\s+(this\s+)?(page|application|job|form))?\W*$', re.I)
CLICKABLE = {'BUTTON', 'A', 'DIV', 'SPAN', 'LI'}


def attrs(node):
    a = node.get('attributes') or []
    return dict(zip(a[::2], a[1::2]))


def text_of(node):
    if node.get('nodeType') == 3:
        return node.get('nodeValue', '')
    out = ''
    for c in node.get('children') or []:
        out += text_of(c)
    for s in node.get('shadowRoots') or []:
        out += text_of(s)
    return out


def walk(node, frames=()):
    """Yield (element, chain of iframe nodes it lives in)."""
    if node.get('nodeType') == 1:
        yield node, frames
    for c in node.get('children') or []:
        yield from walk(c, frames)
    for s in node.get('shadowRoots') or []:
        yield from walk(s, frames)
    cd = node.get('contentDocument')
    if cd:
        yield from walk(cd, frames + (node,))


def candidates(root):
    found = []
    for el, frames in walk(root):
        if el['nodeName'] not in CLICKABLE:
            continue
        txt = ' '.join(text_of(el).split())
        if not txt or len(txt) > 40 or not LABEL.match(txt):
            continue
        a = attrs(el)
        role_btn = el['nodeName'] in ('BUTTON', 'A') or a.get('role') == 'button'
        # prefer 'Autofill This Page' over the 'Autofill' tab, then real buttons
        action = 0 if re.search(r'page|application|job|form', txt, re.I) else 1  # the tab is just 'Autofill'
        found.append((action, 0 if role_btn else 1, el, frames, txt))
    found = [f for f in found if f[0] == 0]  # never click the bare 'Autofill' tab
    found.sort(key=lambda t: (t[0], t[1]))  # stable: document order within a tier
    return found


def center(ws, node_id):
    box = ws.send('DOM.getBoxModel', {'nodeId': node_id})['model']['content']
    xs, ys = box[0::2], box[1::2]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def click_node(page, ws, el, frames, js_click):
    nid = el['nodeId']
    try:
        ws.send('DOM.scrollIntoViewIfNeeded', {'nodeId': nid})
    except browser.PWError:
        pass
    if not js_click:
        try:
            x, y = center(ws, nid)
            for fr in frames:  # box coordinates are relative to the owning frame; add each iframe's offset
                bx = ws.send('DOM.getBoxModel', {'nodeId': fr['nodeId']})['model']['content']
                x, y = x + min(bx[0::2]), y + min(bx[1::2])
            page.mouse.click(x, y)
            return 'mouse click at (%d, %d)' % (x, y)
        except browser.PWError as e:
            print('note: mouse click not possible (%s); using element.click()' % browser.short(e))
    obj = ws.send('DOM.resolveNode', {'nodeId': nid})['object']['objectId']
    ws.send('Runtime.callFunctionOn', {'objectId': obj, 'functionDeclaration': 'function(){this.click()}'})
    return 'element.click()'


def panel_text(ws):
    root = ws.send('DOM.getDocument', {'depth': -1, 'pierce': True})['root']
    parts = []
    for el, _ in walk(root):
        if el['nodeName'] in ('SCRIPT', 'STYLE'):
            continue
        for c in el.get('children') or []:
            if c.get('nodeType') == 3 and c.get('nodeValue', '').strip():
                parts.append(c['nodeValue'].strip())
    return ' '.join(parts)


def wait_done(ws, timeout):
    """Poll the Simplify panel until it reports completion. Returns the summary string or None."""
    time.sleep(1.5)  # let a stale result from an earlier run clear
    deadline = time.time() + timeout
    while True:
        res = summary(panel_text(ws))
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
    ap.add_argument('--tab', default=None, help='tab index from cdp_act.py tabs, or tab id (default: visible tab)')
    ap.add_argument('--wait', type=float, default=30, help='seconds to keep looking for the button (default 30)')
    ap.add_argument('--done-timeout', type=float, default=90, help='seconds to wait for "Autofill complete" (default 90)')
    ap.add_argument('--no-wait-done', action='store_true', help='return right after the click')
    ap.add_argument('--dry-run', action='store_true', help='find the button but do not click')
    ap.add_argument('--js-click', action='store_true', help='use element.click() instead of mouse events')
    args = ap.parse_args(argv)
    host = ''
    ws = None
    try:
        tab, page = sess.pick(args.tab)
        host = browser.host_of(tab.get('url', ''))
        ws = browser.cdp(page)
        ws.send('DOM.enable')
        print('tab: %s' % tab.get('url', '')[:120])
        deadline = time.time() + args.wait
        while True:
            root = ws.send('DOM.getDocument', {'depth': -1, 'pierce': True})['root']
            found = candidates(root)
            if found or time.time() >= deadline:
                break
            time.sleep(1)
        if not found:
            done = summary(panel_text(ws))
            if done:  # autofill already ran on this page: the panel swaps its button for the result
                print('already autofilled: the Simplify panel shows "%s". Do not run it again on this page; audit the fields' % done)
                metrics.log('simplify', True, how='already_done', host=host, summary=done[:100])
                return
            print('NOT FOUND: no "Autofill" button in the page, its shadow roots or iframes after %gs. '
                  'Is Simplify installed, signed in, and its panel open on a page with a form?' % args.wait)
            metrics.log('simplify', False, why='button not found', host=host)
            sys.exit(1)
        _, _, el, frames, txt = found[0]
        print('found: <%s> %r%s (%d candidate%s)' % (el['nodeName'].lower(), txt,
              ' in iframe' if frames else '', len(found), '' if len(found) == 1 else 's'))
        if args.dry_run:
            return
        print('clicked via ' + click_node(page, ws, el, frames, args.js_click))
        if args.no_wait_done:
            return
        print('waiting for Simplify to finish...')
        # A click Simplify did not register leaves its button in place: after a while, if the button is still there and
        # nothing reports completion, click it once more (Meta and STERIS finished only after a second click).
        res = wait_done(ws, min(20, args.done_timeout))
        if not res and args.done_timeout > 20:
            again = candidates(ws.send('DOM.getDocument', {'depth': -1, 'pierce': True})['root'])
            if again:
                _, _, el2, frames2, _ = again[0]
                print('the Autofill button is still there after 20 s; clicked again via ' + click_node(page, ws, el2, frames2, args.js_click))
            res = wait_done(ws, args.done_timeout - 20)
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
    finally:
        if ws is not None:
            try:
                ws.detach()
            except Exception:
                pass


if __name__ == '__main__':
    browser.main_for('simplify_autofill')
