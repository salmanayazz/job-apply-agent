#!/usr/bin/env python3
"""Scrolling that looks like a person's: mouse-wheel steps (the engine paces them as a burst of detents), never the one-frame
jump of scrollIntoView / scrollTo or of Playwright's own auto-scroll before a click.

  bring_into_view(el)       put an element fully on screen: scrolls the page, or the list / panel it sits in
  scroll_page(page, edge)   'top' or 'bottom' (or a signed pixel count) by wheel steps until the page stops moving

Script scrollIntoView stays as the last resort for what a wheel cannot reach (an element inside an iframe, a container that
does not scroll with the wheel)."""
import time
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

# Walks the scroll containers outside the element, outermost first: each container must be on screen, then the element inside
# the innermost one. Returns null when all are, else {dy, x, y, top}: the scroll that centres the first thing that is out of
# view in the container that clips it, where to put the pointer, and whether the element is in the top document (a wheel at
# x,y reaches it only then).
NEED_JS = r"""e => {
  const M = 24;
  const up = n => n.parentElement || (n.getRootNode && n.getRootNode().host) || null;
  const chain = [];
  for (let c = up(e); c && c !== document.body && c !== document.documentElement; c = up(c)) {
    const s = getComputedStyle(c);
    if (/(auto|scroll)/.test(s.overflowY) && c.scrollHeight > c.clientHeight + 2) chain.unshift(c);
  }
  const top = window === window.top;
  const targets = chain.concat([e]);   // each must be on screen in the container directly around it, outermost first
  for (let i = 0; i < targets.length; i++) {
    const r = targets[i].getBoundingClientRect();
    if (!r.width && !r.height) return null;
    for (const box of [i ? chain[i - 1] : null]) {   // only the container it sits directly in: the outer ones were checked for it
      let b = {top: 0, bottom: innerHeight, left: 0, right: innerWidth};
      if (box) { const q = box.getBoundingClientRect(); b = {top: Math.max(q.top, 0), bottom: Math.min(q.bottom, innerHeight), left: q.left, right: q.right}; }
      const h = b.bottom - b.top;
      if (h <= 0) continue;
      const fits = r.height <= h - 2 * M;
      const mid = r.top + r.height / 2;
      const inside = fits ? (r.top >= b.top + M && r.bottom <= b.bottom - M) : (mid >= b.top && mid <= b.bottom);
      if (!inside) return {dy: Math.round(mid - (b.top + b.bottom) / 2), x: Math.round((b.left + b.right) / 2), y: Math.round((b.top + b.bottom) / 2), top};
    }
  }
  return null;
}"""


def _page(el):
    return el.owner_frame().page


def bring_into_view(el, tries=8):
    """Wheel-scroll `el` on screen. Never raises for a scroll that does not work: the instant scroll finishes the job."""
    try:
        page = _page(el)
        for _ in range(tries):
            need = el.evaluate(NEED_JS)
            if not need:
                return
            if not need['top'] or not need['dy']:
                break
            page.mouse.move(need['x'], need['y'])
            page.mouse.wheel(0, float(need['dy']))
            time.sleep(0.4)
        if el.evaluate(NEED_JS):
            el.evaluate("e => e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'})")
    except Exception:  # noqa: BLE001  a scroll helper must never be the reason an action fails
        pass


def scroll_page(page, where, max_steps=40):
    """Scroll the page to its 'top' or 'bottom' with wheel steps of one viewport, until it stops moving."""
    w, h = page.evaluate('() => [innerWidth, innerHeight]')
    page.mouse.move(w / 2, h / 2)
    step = (-1 if where == 'top' else 1) * float(h)
    last = None
    for _ in range(max_steps):
        page.mouse.wheel(0, step)
        time.sleep(0.35)
        y = page.evaluate('() => scrollY')
        if y == last:
            break
        last = y
