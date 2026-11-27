(spec) => {
  // Runs in ONE frame (cdp_act.py runs it in every frame, cross-origin ones included, and keeps the best score).
  // Returns null or {score, in_dialog, items: [{el, geo, info}]} for the best-scoring matches in this frame.
  const docs = [];
  const walk = d => { docs.push(d); for (const e of d.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot); };  // open shadow roots
  walk(document);
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const norm = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  // Only button-like inputs may use .value as their label. Never read the value of a text, email or password field:
  // that value is what the user typed (it once echoed a password into tool output).
  const isBtnInput = e => e.tagName === 'INPUT' && /^(submit|button|reset)$/i.test(e.type || '');
  const label = e => (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT')
    ? ((isBtnInput(e) ? e.value : '') || e.getAttribute('aria-label') || e.placeholder || e.name || '')
    : (e.innerText || e.getAttribute('aria-label') || '');
  const TRAP = /robots? only|do not enter|beecatcher|honeypot/i;
  // Choice buttons: a question answered by a row of short plain buttons (Yes / No) instead of radios.
  const isChoiceBtn = e => { if (e.tagName !== 'BUTTON' || e.getAttribute('aria-haspopup')) return false;
    const t = norm(e.innerText); if (!t || t.length > 40 || (e.getAttribute('type') || '').toLowerCase() === 'submit') return false;
    const sib = e.parentElement ? [...e.parentElement.children].filter(x => x.tagName === 'BUTTON') : [];
    return sib.length >= 2 && sib.length <= 8; };
  let cands = [];
  for (const D of docs) {
    if (spec.sel) {
      for (const e of D.querySelectorAll(spec.sel)) cands.push([e, 0]);
    } else if (spec.label) {
      const want = norm(spec.label);
      for (const e of D.querySelectorAll('input,select,textarea,[contenteditable=true],[role=combobox],[role=textbox],[role=radio],[role=checkbox],button[aria-haspopup],[aria-haspopup=listbox]')) {
        if (e.type === 'hidden') continue;
        const names = [];
        if (e.labels) for (const l of e.labels) names.push(l.innerText);
        names.push(e.getAttribute('aria-label'), e.placeholder, e.name, e.id, e.getAttribute('data-automation-id'), e.getAttribute('data-testid'), e.getAttribute('data-test'), e.getAttribute('data-qa'), e.title);
        if (/^(radio|checkbox)$/.test(e.getAttribute('role') || '')) names.push(e.innerText);
        if (names.some(n => TRAP.test(n || ''))) continue;
        const lb = e.getAttribute('aria-labelledby');
        const root = e.getRootNode();
        if (lb) for (const id of lb.split(' ')) { const n = root.getElementById ? root.getElementById(id) : document.getElementById(id); if (n) names.push(n.innerText); }
        let score = 99;
        for (const n of names) { const t = norm(n); if (!t) continue;
          if (t === want) score = Math.min(score, 0); else if (t.includes(want)) score = Math.min(score, 1); }
        if (score < 99) cands.push([e, score]);
      }
      for (const e of D.querySelectorAll('button')) {
        if (!isChoiceBtn(e)) continue;
        const t = norm(e.innerText), a = norm(e.getAttribute('aria-label'));
        if (t === want || a === want) cands.push([e, 0]); else if (t.includes(want) || (a && a.includes(want))) cands.push([e, 1]);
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
    } else if (spec.near) {
      // --near alone: every control; the --near filter below keeps those in the tightest group that mentions the question.
      for (const e of D.querySelectorAll('input:not([type=hidden]),select,textarea,[role=combobox],[role=radio],[role=checkbox],[role=textbox],button[aria-haspopup],[aria-haspopup=listbox],button'))
        if (e.tagName !== 'BUTTON' || e.getAttribute('aria-haspopup') || isChoiceBtn(e)) cands.push([e, 4]);
    }
  }
  // Custom radios/checkboxes hide the real input and show its label: accept those, and click the label.
  const proxyOf = e => (/^(radio|checkbox)$/.test(e.type || '') && !vis(e) && e.labels) ? ([...e.labels].find(vis) || null) : null;
  cands = cands.filter(c => vis(c[0]) || proxyOf(c[0]));
  // Fallback for questions whose text is a plain element above the control (no <label for>; Workday question dropdowns
  // carry only their current answer in aria-label): the tightest ancestor that holds exactly one VISIBLE control and
  // whose text contains the wanted label. Ranked after every real label match.
  const CTRL = 'input:not([type=hidden]),select,textarea,[role=combobox],button[aria-haspopup],[aria-haspopup=listbox],[role=textbox]';
  // visible to a person: Workday puts a 1px, transparent validation input next to each question's real control
  const shownCtrl = e => { if (!vis(e)) return false; const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2 && getComputedStyle(e).opacity !== '0'; };
  const visCtrls = c => [...c.querySelectorAll(CTRL)].filter(shownCtrl);
  if (spec.label && !cands.length) {
    const want = norm(spec.label);
    for (const D of docs) for (const e of D.querySelectorAll(CTRL)) {
      if (!shownCtrl(e)) continue;
      let c = e.parentElement;
      for (let i = 0; i < 8 && c; i++, c = c.parentElement) {
        const t = norm(c.innerText); if (t.length > 1500) break;
        if (visCtrls(c).length > 1) break;
        if (t.includes(want)) { cands.push([e, 3]); break; }
      }
    }
  }
  // --near "question text": keep only controls whose surrounding question/group contains that text.
  if (spec.near) {
    const nw = norm(spec.near);
    // size of the smallest block around the control that mentions the question; the tightest block wins
    // A block that holds several single-answer controls (dropdowns, text boxes) spans several questions: not "near".
    const single = 'select,textarea,input:not([type=hidden]):not([type=radio]):not([type=checkbox]),[role=combobox],button[aria-haspopup],[aria-haspopup=listbox]';
    const sizeOf = e => { let c = e; for (let i = 0; i < 8 && c; i++, c = c.parentElement) {
      const t = norm(c.innerText); if (t.length > 1500) return 1e9;
      if (t.includes(nw)) return [...c.querySelectorAll(single)].filter(shownCtrl).length > 1 ? 1e9 : t.length; } return 1e9; };
    const dd = cands.map(c => sizeOf(c[0])); const m = Math.min(...dd);
    cands = m < 1e9 ? cands.filter((c, i) => dd[i] === m) : [];   // no control near that text: no match, never a guess
  }
  // If a popup or modal dialog is open, only its own controls count (the page behind it is not clickable).
  const dlgs = [...document.querySelectorAll('[role=dialog],[aria-modal=true]')].filter(vis);
  let inDialog = false;
  if (dlgs.length) { const inside = cands.filter(c => dlgs.some(d => d.contains(c[0]))); if (inside.length) { cands = inside; inDialog = true; } }
  cands.sort((a, b) => a[1] - b[1]);
  if (!cands.length) return null;
  // Several equal matches (a stale sign-in form left under a create-account form): the one another element covers goes last.
  const covered = el => { const g = proxyOf(el) || el; const r = g.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return false;   // off screen: unknown, keep its place
    const root = g.getRootNode(); const t = (root.elementFromPoint ? root : document).elementFromPoint(x, y);
    if (!t || t === g || g.contains(t) || t.contains(g)) return false;
    if (t.getAttribute && t.getAttribute('data-automation-id') === 'click_filter') return false;
    return !(g.labels && [...g.labels].some(l => l.contains(t))); };
  const best = cands.filter(c => c[1] === cands[0][1]).map(c => [c[0], covered(c[0])]);
  if (best.length > 1) best.sort((a, b) => a[1] - b[1]);
  return {score: cands[0][1], in_dialog: inDialog, items: best.map(([el, cov]) => {
    return {el: el, geo: proxyOf(el) || el,
            info: {tag: el.tagName.toLowerCase(), type: el.type || '', disabled: !!el.disabled, covered: cov,
                   text: label(el).replace(/\s+/g, ' ').trim().slice(0, 60)}};
  })};
}
