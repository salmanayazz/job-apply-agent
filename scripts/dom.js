(() => {
 const docs = [];
 const cross = [];
 const walk = (d, depth) => {
   docs.push(d);
   for (const e of d.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot, depth);  // open shadow roots (SmartRecruiters, many web components)
   if (depth > 4) return;
   for (const f of d.querySelectorAll('iframe,frame')) {
     let ok = false;
     try { const cd = f.contentDocument; if (cd && cd.documentElement) { ok = true; walk(cd, depth + 1); } } catch (e) {}
     const r = f.getBoundingClientRect();
     if (!ok && f.src && r.width > 2 && r.height > 2) cross.push(f.src.slice(0, 160));
   }
 };
 walk(document, 0);
 const vis = e => { const r = e.getBoundingClientRect(); const cs = e.ownerDocument.defaultView.getComputedStyle(e);
   return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
 const frameOffset = (doc) => {
   let ox = 0, oy = 0, w = doc.defaultView;
   while (w && w.frameElement) {
     const fr = w.frameElement.getBoundingClientRect();
     ox += fr.left + w.frameElement.clientLeft; oy += fr.top + w.frameElement.clientTop;
     w = w.parent;
   }
   return [ox, oy];
 };
 const offX = (outerWidth - innerWidth) / 2;
 const offY = outerHeight - innerHeight - 2 * offX;
 const mid = innerHeight / 2;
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
 let nested = 0;
 for (const D of docs) {
   const inFrame = (D.ownerDocument || D) !== document;
   if (inFrame) nested++;
   const off = frameOffset(D.ownerDocument || D);
   for (const e of D.querySelectorAll(SEL)) {
     if (seen.has(e) || !vis(e)) continue;
     const isField = e.tagName === 'INPUT' && !/^(submit|button|reset)$/i.test(e.type || '') || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT';
     const t = ((isField ? '' : (e.innerText || e.value)) || e.getAttribute('aria-label') || e.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
     if (!t) continue;
     const href = (e.href || '').slice(0, 110);
     const k = t + '|' + href + '|' + e.tagName + '|' + inFrame;
     if (seen.has(k)) continue;
     seen.add(e); seen.add(k);
     const r = e.getBoundingClientRect();
     const top = r.top + off[1], left = r.left + off[0];
     buttons.push({text: t + (inFrame ? ' [in iframe]' : ''), tag: e.tagName.toLowerCase(), href: href, visible: true,
       in_viewport: top + r.height > 0 && top < innerHeight, disabled: !!e.disabled,
       x: Math.round(screenX + offX + left + r.width / 2), y: Math.round(screenY + offY + top + r.height / 2),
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
     fields.push({label: lab + (inFrame ? ' [in iframe]' : ''), type: e.tagName === 'BUTTON' ? 'dropdown' : (e.type || e.tagName.toLowerCase()), required: !!(e.required || e.getAttribute('aria-required') === 'true'), filled: filled});
   }
 }
 return JSON.stringify({url: location.href, title: document.title, visibility: document.visibilityState,
   scrollY: Math.round(scrollY), page_height: document.documentElement.scrollHeight, viewport_height: innerHeight,
   at_bottom: scrollY + innerHeight >= document.documentElement.scrollHeight - 2,
   ready: document.readyState, buttons: buttons.slice(0, 80), fields: fields.slice(0, 80),
   iframes: cross.slice(0, 10), same_origin_iframes: nested});
})()
