(spec) => {
  const docs = [];
  const walk = (d, depth) => {
    docs.push(d);
    for (const e of d.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot, depth);  // open shadow roots (SmartRecruiters, many web components)
    if (depth > 4) return;
    for (const f of d.querySelectorAll('iframe,frame')) {
      try { const cd = f.contentDocument; if (cd && cd.documentElement) walk(cd, depth + 1); } catch (e) {}
    }
  };
  walk(document, 0);
  const vis = e => { const r = e.getBoundingClientRect(); const cs = e.ownerDocument.defaultView.getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  // Only button-like inputs may use .value as their label. Never read the value of a text, email or password field:
  // that value is what the user typed (it once echoed a password into tool output).
  const isBtnInput = e => e.tagName === 'INPUT' && /^(submit|button|reset)$/i.test(e.type || '');
  const label = e => (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT')
    ? ((isBtnInput(e) ? e.value : '') || e.getAttribute('aria-label') || e.placeholder || e.name || '')
    : (e.innerText || e.getAttribute('aria-label') || '');
  const frameOffset = (doc) => {
    let ox = 0, oy = 0, w = doc.defaultView;
    while (w && w.frameElement) {
      const fr = w.frameElement.getBoundingClientRect();
      ox += fr.left + w.frameElement.clientLeft; oy += fr.top + w.frameElement.clientTop;
      w = w.parent;
    }
    return [ox, oy];
  };
  let cands = [];
  for (const D of docs) {
    if (spec.sel) {
      for (const e of D.querySelectorAll(spec.sel)) cands.push([e, 0]);
    } else if (spec.label) {
      const want = norm(spec.label);
      for (const e of D.querySelectorAll('input,select,textarea,[contenteditable=true],[role=combobox],[role=textbox],button[aria-haspopup],[aria-haspopup=listbox]')) {
        if (e.type === 'hidden') continue;
        const names = [];
        if (e.labels) for (const l of e.labels) names.push(l.innerText);
        names.push(e.getAttribute('aria-label'), e.placeholder, e.name, e.id, e.getAttribute('data-automation-id'), e.getAttribute('data-testid'), e.getAttribute('data-test'), e.getAttribute('data-qa'), e.title);
        if (names.some(n => /robots? only|do not enter|beecatcher|honeypot/i.test(n || ''))) continue;
        const lb = e.getAttribute('aria-labelledby');
        if (lb) for (const id of lb.split(' ')) { const n = D.getElementById(id); if (n) names.push(n.innerText); }
        let score = 99;
        for (const n of names) { const t = norm(n); if (!t) continue;
          if (t === want) score = Math.min(score, 0); else if (t.includes(want)) score = Math.min(score, 1); }
        if (score < 99) cands.push([e, score]);
      }
    } else if (spec.text) {
      const want = norm(spec.text);
      for (const e of D.querySelectorAll('a,button,input[type=submit],input[type=button],[role=button],[role=link],[role=option],[role=tab],[role=menuitem],[data-automation-id=promptOption],[data-automation-id=menuItem],oc-button,spl-button,label,summary,li')) {
        const t = norm(label(e));
        if (!t) continue;
        let score = 99;
        if (t === want) score = 0; else if (t.startsWith(want)) score = 1;
        else if (t.includes(want) && t.length < want.length + 40) score = 2;
        if (score < 99) cands.push([e, score]);
      }
    }
  }
  // Custom radios/checkboxes (Oracle, Workday, many ATSs) hide the real input and show its label: accept those, click the label.
  const proxyOf = e => (/^(radio|checkbox)$/.test(e.type || '') && !vis(e) && e.labels) ? ([...e.labels].find(vis) || null) : null;
  cands = cands.filter(c => vis(c[0]) || spec.hidden_ok || proxyOf(c[0]));
  // --near "question text": keep only controls whose surrounding question/group contains that text (several Yes/No radios share the label 'No').
  if (spec.near) {
    const nw = norm(spec.near);
    const depthOf = e => { let c = e; for (let i = 0; i < 7 && c; i++, c = c.parentElement) {
      const t = norm(c.innerText); if (t.length > 1500) return 99; if (t.includes(nw)) return i; } return 99; };
    const dd = cands.map(c => depthOf(c[0])); const m = Math.min(...dd);   // the tightest group that mentions the question wins
    const near = m < 99 ? cands.filter((c, i) => dd[i] === m) : [];
    if (near.length) cands = near;
  }
  // If a popup or modal dialog is open, only its own controls count (the page behind it is not clickable).
  const dlgs = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].filter(d => { const r = d.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  if (dlgs.length) { const inside = cands.filter(c => dlgs.some(d => d.contains(c[0]))); if (inside.length) cands = inside; }
  cands.sort((a, b) => a[1] - b[1]);
  if (!cands.length) return {found: false, count: 0};
  const best = cands.filter(c => c[1] === cands[0][1]);
  const el = (best[spec.nth] || best[0])[0];
  const geo = proxyOf(el) || el;
  geo.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const r = geo.getBoundingClientRect();
  const lx = r.left + r.width / 2, ly = r.top + r.height / 2;
  const off = frameOffset(el.ownerDocument);
  const x = Math.round(off[0] + lx), y = Math.round(off[1] + ly);
  const rootN = el.getRootNode();
  const top = (rootN.elementFromPoint ? rootN : el.ownerDocument).elementFromPoint(lx, ly);
  const topOk = t => !!t && (geo === el ? (el.contains(t) || t.contains(el)) : (geo.contains(t) || t.contains(geo) || el.contains(t)));
  // Workday (and some others) lay a transparent overlay such as data-automation-id=click_filter over their buttons on
  // purpose: the overlay is what receives the click. A real mouse click at this point is correct, so it is not 'covered'.
  const sameControl = t => !!t && t !== el && (t.getAttribute('data-automation-id') === 'click_filter' ||
    (t.parentElement === el.parentElement && norm(t.getAttribute('aria-label')) !== '' && norm(t.getAttribute('aria-label')) === norm(label(el))));
  const overlay = sameControl(top);
  const covered = !!top && !overlay && !topOk(top);
  window.__act = el;
  return {found: true, count: best.length, tag: el.tagName.toLowerCase(), type: el.type || '',
          in_iframe: el.ownerDocument !== document,
          text: label(el).replace(/\s+/g, ' ').trim().slice(0, 60),
          x: x, y: y, disabled: !!el.disabled, covered: covered, overlay: overlay,
          covered_by: covered ? (top.tagName.toLowerCase() + ' ' + (top.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40)) : ''};
}
