#!/usr/bin/env python3
"""Save a tab of the agent browser as one HTML file (the review UI's job-page snapshot; see ui/store.py).

  page_capture.py --out PATH [--tab N] [--url URL]

With --url the tab first navigates there. The page is scrolled to the bottom and back so lazy content renders,
then saved without its scripts: stylesheets the page can read are inlined, the rest stay as absolute links, and
a <base> makes images and links resolve against the page URL. Firefox has no MHTML capture, so images are not
embedded; an image the site later removes will not show.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import browser  # noqa: E402
import smooth_scroll  # noqa: E402

SERIALIZE = r"""() => {
  const doc = document.documentElement.cloneNode(true);
  for (const s of doc.querySelectorAll('script, noscript, iframe[src^="javascript:"]')) s.remove();
  const live = [...document.querySelectorAll('link[rel~="stylesheet"], style')];
  const copies = [...doc.querySelectorAll('link[rel~="stylesheet"], style')];
  live.forEach((el, i) => {
    const c = copies[i];
    if (!c) return;
    try {
      const css = [...el.sheet.cssRules].map(r => r.cssText).join('\n');
      const st = document.createElement('style');
      st.textContent = css;
      c.replaceWith(st);
    } catch (e) {  // cross-origin sheet: keep the link, absolute
      if (c.tagName === 'LINK') c.setAttribute('href', el.href);
    }
  });
  for (const el of doc.querySelectorAll('*')) {
    for (const a of [...el.attributes]) if (/^on/i.test(a.name)) el.removeAttribute(a.name);
  }
  let head = doc.querySelector('head');
  if (!head) { head = document.createElement('head'); doc.prepend(head); }
  for (const b of head.querySelectorAll('base')) b.remove();
  const base = document.createElement('base');
  base.href = location.href;
  head.prepend(base);
  return '<!doctype html>\n' + doc.outerHTML;
}"""


def run(sess, argv):
    ap = argparse.ArgumentParser(prog='page_capture.py', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', required=True)
    ap.add_argument('--tab', default=None)
    ap.add_argument('--url')
    args = ap.parse_args(argv)
    _, page = sess.pick(args.tab)
    if args.url:
        try:
            page.goto(args.url, wait_until='load', timeout=25000)
        except browser.PWTimeout:
            pass
        time.sleep(2)
    try:  # scroll to trigger lazy content, then back
        smooth_scroll.scroll_page(page, 'bottom', max_steps=15)
        time.sleep(1)
        smooth_scroll.scroll_page(page, 'top', max_steps=15)
    except browser.PWError:
        pass
    html = page.evaluate(SERIALIZE)
    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(html)
    print('saved %s (%d bytes) from %s' % (args.out, len(html), page.url[:150]))
    return 0


if __name__ == '__main__':
    argv = sys.argv[1:]
    if '--out' in argv:
        i = argv.index('--out') + 1
        argv[i] = os.path.abspath(argv[i])
    code, out = browser.dispatch('page_capture', argv)
    sys.stdout.write(out)
    sys.exit(code)
