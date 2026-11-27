(off) => {
 // Runs in ONE frame (cdp_dom.py runs it in every frame). off = [x, y] of this frame in the top viewport,
 // so the x,y printed match `cdp_act.py click --xy`.
 const docs = [];
 const walk = d => { docs.push(d); for (const e of d.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot); };  // open shadow roots
 walk(document);
 const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
   return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
 const shownCtrl = e => { if (!vis(e)) return false; const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2 && getComputedStyle(e).opacity !== '0'; };
 const CTRLS = 'input:not([type=hidden]):not([type=radio]):not([type=checkbox]),select,textarea,button[aria-haspopup],[role=combobox]';
 const topH = off[2] || innerHeight;
 const mid = topH / 2;
 const inMulti = e => {  // the Workday multiselect this input belongs to (its own container, never a wider form block)
   const own = e.closest && e.closest('[data-automation-id=multiSelectContainer]'); if (own) return own;
   for (let c = e.parentElement, i = 0; i < 3 && c; i++, c = c.parentElement)
     if (c.querySelector('[data-automation-id=selectedItemList]') && c.querySelectorAll('input:not([type=hidden])').length === 1) return c;
   return null; };
 const shownVal = e => {  // what the user SEES: react-select / Workday multiselect keep the value outside the input
   if (e.tagName === 'BUTTON') return (e.innerText || '').trim();
   const m = inMulti(e);  // multiselect: only chips count, the input holds search text
   if (m) return [...m.querySelectorAll('[data-automation-id=selectedItem]')].map(x => (x.innerText || '').trim()).filter(Boolean).join(', ');
   if (e.value !== undefined && e.value !== '' && e.type !== 'checkbox' && e.type !== 'radio') return String(e.value);
   let c = e;
   for (let i = 0; i < 5 && c; i++, c = c.parentElement) {
     if (i && [...c.querySelectorAll(CTRLS)].filter(shownCtrl).length > 1) break;   // never read another field's value
     const v = c.querySelector && c.querySelector('[class*=singleValue],[class*=single-value],[class*=multiValue],[class*=multi-value],[data-automation-id=selectedItem],[data-automation-id=multiSelectContainer] [data-automation-id=promptOption]');
     if (v && (v.innerText || '').trim()) return v.innerText.trim();
   }
   return '';
 };
 const SEL = 'a,button,input[type=submit],input[type=button],[role=button],[role=link],[role=tab],[role=menuitem],oc-button,spl-button,[class*=button]';
 const buttons = [], fields = [], choices = [], errors = [], answers = [], seen = new Set();
 const withValues = off[3] === 'answers';   // cdp_dom.py --answers: also read what each field shows (never passwords)
 const clean = s => (s || '').replace(/\s+/g, ' ').trim();
 const questionOf = (e, shown) => {   // the question a control answers: its <label>, else the text around it (Workday puts it in plain divs)
   const own = [clean(e.tagName === 'BUTTON' ? e.innerText : ''), ...String(shown || '').split(', ').map(clean)].filter(x => x.length > 1);
   if (e.labels && e.labels[0] && clean(e.labels[0].innerText) && !/^(radio|checkbox)$/.test(e.type || '')) return clean(e.labels[0].innerText).slice(0, 160);
   const grp = e.closest && e.closest('fieldset,[role=radiogroup],[role=group]');
   if (grp && /^(radio|checkbox)$/.test(e.type || '')) {
     const lg = grp.querySelector('legend'); const al = grp.getAttribute('aria-label');
     const lb = grp.getAttribute('aria-labelledby'); const lbt = lb ? clean((document.getElementById(lb) || {}).innerText) : '';
     if (clean(lg && lg.innerText) || al || lbt) return clean((lg && lg.innerText) || al || lbt).slice(0, 160);
   }
   for (let c = e.parentElement, i = 0; i < 8 && c; i++, c = c.parentElement) {
     if ([...c.querySelectorAll(CTRLS)].filter(shownCtrl).length > 1) break;
     let t = clean(c.innerText); for (const o of own) t = t.split(o).join(' ');
     if (/^(radio|checkbox)$/.test(e.type || '')) for (const l of c.querySelectorAll('label')) t = t.split(clean(l.innerText)).join(' ');
     t = clean(t); if (t.length > 3) return t.slice(0, 160);
   }
   return clean(e.getAttribute('aria-label') || e.placeholder || e.name || '').slice(0, 160); };
 for (const D of docs) {
   for (const e of D.querySelectorAll(SEL)) {
     if (seen.has(e) || !vis(e)) continue;
     const isField = e.tagName === 'INPUT' && !/^(submit|button|reset)$/i.test(e.type || '') || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT';
     const t = ((isField ? '' : (e.innerText || e.value)) || e.getAttribute('aria-label') || e.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
     if (!t) continue;
     const href = (e.href || '').slice(0, 110);
     // links with the same text and target are listed once; buttons are kept per position (five YES/NO rows are five rows)
     const rr = e.getBoundingClientRect();
     const k = t + '|' + href + '|' + e.tagName + (href ? '' : '|' + Math.round(rr.left) + ',' + Math.round(rr.top));
     if (seen.has(k)) continue;
     seen.add(e); seen.add(k);
     const r = e.getBoundingClientRect();
     const top = r.top + off[1], left = r.left + off[0];
     buttons.push({text: t, tag: e.tagName.toLowerCase(), href: href,
       in_viewport: top + r.height > 0 && top < topH, disabled: !!e.disabled,
       x: Math.round(left + r.width / 2), y: Math.round(top + r.height / 2),
       scroll_needed_px: Math.round(top + r.height / 2 - mid)});
   }
   for (const e of D.querySelectorAll('input,select,textarea,button[aria-haspopup=listbox]')) {
     if (e.type === 'hidden' || !vis(e)) continue;
     let lab = (e.labels && e.labels[0] ? e.labels[0].innerText : (e.getAttribute('aria-label') || e.placeholder || e.name || '')).trim().replace(/\s+/g, ' ').slice(0, 60);
     const aid = e.getAttribute('data-automation-id') || e.getAttribute('data-testid') || '';
     if (!lab && aid) lab = aid;
     const trap = /robots? only|do not enter|beecatcher|honeypot/i.test(lab + ' ' + aid + ' ' + (e.name || ''));
     if (trap) lab = (lab || aid || e.name) + ' (TRAP FIELD: never fill)';
     if (e.closest && e.closest('[role=dialog],[aria-modal=true]')) lab += ' [in popup]';
     const filled = e.tagName === 'BUTTON' ? !/^(select one|select|choose|--|)$/i.test((e.innerText || '').trim()) : e.type === 'checkbox' || e.type === 'radio' ? e.checked : (inMulti(e) ? shownVal(e).length > 0 : (e.value || '').length > 0 || shownVal(e).length > 0);
     if (e.getAttribute('aria-invalid') === 'true') lab += ' [INVALID]';
     fields.push({label: lab, type: e.tagName === 'BUTTON' ? 'dropdown' : (e.type || e.tagName.toLowerCase()), required: !!(e.required || e.getAttribute('aria-required') === 'true'), filled: filled});
     if (withValues && !trap && e.type !== 'password' && e.type !== 'file' && !(e.type === 'radio' && !e.checked) &&
         (shownCtrl(e) || /^(radio|checkbox)$/.test(e.type))) {
       const rq = !!(e.required || e.getAttribute('aria-required') === 'true');
       let v;
       if (e.type === 'radio') v = clean((e.labels && e.labels[0] && e.labels[0].innerText) || e.value);
       else if (e.type === 'checkbox') v = e.checked ? 'checked' : 'unchecked';
       else if (e.tagName === 'SELECT') v = clean(e.selectedOptions && e.selectedOptions[0] && e.selectedOptions[0].text);
       else v = clean(shownVal(e) || e.value).slice(0, 300);
       const q = e.type === 'checkbox' ? clean((e.labels && e.labels[0] && e.labels[0].innerText) || questionOf(e)).slice(0, 160) : questionOf(e, v);
       answers.push({label: q, value: v, required: rq, type: e.tagName === 'BUTTON' ? 'dropdown' : (e.type || e.tagName.toLowerCase())});
     }
   }
   if (withValues) for (const e of D.querySelectorAll('input[type=radio],input[type=checkbox]')) {
     if (vis(e) || !e.labels || ![...e.labels].some(vis) || (e.type === 'radio' && !e.checked)) continue;
     const lt = clean(e.labels[0].innerText);
     answers.push({label: e.type === 'radio' ? questionOf(e) : lt.slice(0, 160), value: e.type === 'radio' ? lt : (e.checked ? 'checked' : 'unchecked'),
                   required: !!e.required, type: e.type});
   }
   // Questions answered by a row of plain buttons (Yes / No) instead of radios: question text and which one is selected.
   const SELC = /(^|[\s_-])(selected|active|checked|pressed|is-?selected|is-?active)([\s_-]|$)/i;
   const state = b => { for (const k of ['aria-pressed', 'aria-checked', 'aria-selected']) { const a = b.getAttribute(k); if (a === 'true' || a === 'false') return a === 'true'; }
     const ds = b.getAttribute('data-state'); if (ds) return /^(on|checked|active|selected)$/.test(ds);
     return SELC.test(b.className || '') ? true : null; };
   const rows = new Set();
   for (const b of D.querySelectorAll('button')) {
     const row = b.parentElement; if (!row || rows.has(row) || !vis(b)) continue;
     const bs = [...row.children].filter(x => x.tagName === 'BUTTON' && vis(x) && !x.getAttribute('aria-haspopup'));
     if (bs.length < 2 || bs.length > 8 || bs.some(x => { const t = (x.innerText || '').trim(); return !t || t.length > 40 || (x.getAttribute('type') || '').toLowerCase() === 'submit'; })) continue;
     rows.add(row);
     let q = '', c = row;
     for (let i = 0; i < 4 && c && !q; i++, c = c.parentElement) {
       let t = (c.innerText || '').replace(/\s+/g, ' ').trim();
       for (const x of bs) t = t.replace((x.innerText || '').replace(/\s+/g, ' ').trim(), '');
       t = t.trim(); if (t.length > 3) q = t.slice(0, 100);
     }
     if (!q) continue;   // a toolbar or tab row, not a question
     const st = bs.map(state); const anyKnown = st.some(s => s === true);
     if (withValues) { const sel = bs.filter((x, i) => st[i] === true).map(x => clean(x.innerText));
       answers.push({label: q, value: sel.length ? sel.join(', ') : (anyKnown ? '' : '(selected state not shown)'), required: false, type: 'buttons'}); }
     choices.push({question: q, options: bs.map((x, i) => (x.innerText || '').trim().replace(/\s+/g, ' ') +
       (st[i] === true ? ' [SELECTED]' : anyKnown ? '' : ' [?]')).join(' / ')});
   }
   for (const e of D.querySelectorAll('[role=alert],[aria-live=assertive],[class*=error],[class*=Error],[class*=invalid-feedback],[data-automation-id*=error],[id*=error]')) {
     if (e.tagName === 'INPUT' || e.tagName === 'FORM' || !vis(e)) continue;
     const t = (e.innerText || '').replace(/\s+/g, ' ').trim();
     if (t && t.length <= 200 && !errors.includes(t) && !errors.some(x => x.includes(t))) errors.push(t);
   }
 }
 return {url: location.href, title: document.title, visibility: document.visibilityState, choices: choices.slice(0, 40), errors: errors.slice(0, 20), answers: answers.slice(0, 150),
   text: document.body ? document.body.innerText : '',
   scrollY: Math.round(scrollY), page_height: document.documentElement.scrollHeight, viewport_height: innerHeight,
   at_bottom: scrollY + innerHeight >= document.documentElement.scrollHeight - 2,
   ready: document.readyState, buttons: buttons.slice(0, 80), fields: fields.slice(0, 80)};
}
