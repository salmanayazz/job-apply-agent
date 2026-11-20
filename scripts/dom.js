(off) => {
 // Runs in ONE frame (cdp_dom.py runs it in every frame). off = [x, y] of this frame in the top viewport,
 // so the x,y printed match `cdp_act.py click --xy`.
 const docs = [];
 const walk = d => { docs.push(d); for (const e of d.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot); };  // open shadow roots
 walk(document);
 const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
   return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
 const topH = off[2] || innerHeight;
 const mid = topH / 2;
 const shownVal = e => {  // what the user SEES: react-select / Workday multiselect keep the value outside the input
   if (e.tagName === 'BUTTON') return (e.innerText || '').trim();
   if (e.value !== undefined && e.value !== '' && e.type !== 'checkbox' && e.type !== 'radio') return String(e.value);
   let c = e;
   for (let i = 0; i < 5 && c; i++, c = c.parentElement) {
     const v = c.querySelector && c.querySelector('[class*=singleValue],[class*=single-value],[class*=multiValue],[class*=multi-value],[data-automation-id=selectedItem],[data-automation-id=multiSelectContainer] [data-automation-id=promptOption]');
     if (v && (v.innerText || '').trim()) return v.innerText.trim();
   }
   return '';
 };
 const SEL = 'a,button,input[type=submit],input[type=button],[role=button],[role=link],[role=tab],[role=menuitem],oc-button,spl-button,[class*=button]';
 const buttons = [], fields = [], seen = new Set();
 for (const D of docs) {
   for (const e of D.querySelectorAll(SEL)) {
     if (seen.has(e) || !vis(e)) continue;
     const isField = e.tagName === 'INPUT' && !/^(submit|button|reset)$/i.test(e.type || '') || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT';
     const t = ((isField ? '' : (e.innerText || e.value)) || e.getAttribute('aria-label') || e.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
     if (!t) continue;
     const href = (e.href || '').slice(0, 110);
     const k = t + '|' + href + '|' + e.tagName;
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
     const filled = e.tagName === 'BUTTON' ? !/^(select one|select|choose|--|)$/i.test((e.innerText || '').trim()) : e.type === 'checkbox' || e.type === 'radio' ? e.checked : (e.value || '').length > 0 || shownVal(e).length > 0;
     fields.push({label: lab, type: e.tagName === 'BUTTON' ? 'dropdown' : (e.type || e.tagName.toLowerCase()), required: !!(e.required || e.getAttribute('aria-required') === 'true'), filled: filled});
   }
 }
 return {url: location.href, title: document.title, visibility: document.visibilityState,
   scrollY: Math.round(scrollY), page_height: document.documentElement.scrollHeight, viewport_height: innerHeight,
   at_bottom: scrollY + innerHeight >= document.documentElement.scrollHeight - 2,
   ready: document.readyState, buttons: buttons.slice(0, 80), fields: fields.slice(0, 80)};
}
