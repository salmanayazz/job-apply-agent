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
 const AREA = 'form,[role=dialog],[aria-modal=true],main,[role=main]';
 const CHROME = 'header,nav,[role=banner],[role=navigation]';   // site chrome: its controls are not questions
 const SEL = 'a,button,input[type=submit],input[type=button],[role=button],[role=link],[role=tab],[role=menuitem],oc-button,spl-button,[class*=button]';
 const buttons = [], others = [], questions = [], errors = [], seen = new Set(), choiceBtns = new Set();
 let hidden = 0;   // clickables left out of the default list (see AREA)
 const withValues = off[3] === 'answers';   // cdp_dom.py --answers: also read what each field shows (never passwords)
 const showAll = off[4] === 'all' || off[4] === 'plain' || off[4] === 'full';   // cdp_dom.py --refs --all: list every link
 const full = off[4] === 'full';            // cdp_dom.py --refs --full: also list every other element the page makes interactive
 const plain = off[4] === 'plain';          // plain cdp_dom.py (no --refs): the unfiltered list, question controls included
 const INTERACTIVE_ROLE = /^(option|switch|slider|spinbutton|listbox|textbox|searchbox|checkbox|radio|menuitem|menuitemradio|menuitemcheckbox|treeitem|gridcell|combobox|tab|button|link)$/;
 const clean = s => (s || '').replace(/\s+/g, ' ').trim();
 const OTHERS_MAX = 150;
 // where an element is: in the viewport, its centre in top-page coordinates, and how far to scroll to centre it
 const place = e => {
   const r = e.getBoundingClientRect(), top = r.top + off[1], left = r.left + off[0], cy = top + r.height / 2;
   return {in_viewport: top + r.height > 0 && top < topH, x: Math.round(left + r.width / 2), y: Math.round(cy), scroll_needed_px: Math.round(cy - mid)};
 };
 // Stable refs: every listed element gets data-agent-ref="eN" and keeps it on later inspections (ref.js).
 const refOf = __REF_OF__;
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
 const optText = e => clean((e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') || e.value);
 const reqd = e => !!(e.required || e.getAttribute('aria-required') === 'true' || (e.closest && e.closest('[aria-required=true],[data-required=true]'))
   || (e.labels && e.labels[0] && e.labels[0].querySelector('[class*=required i],[class*=asterisk i]')));
 const STAR = /\s*\.?\s*\*+\s*$/;   // a trailing * is the page's required mark: dropped from the label, the question is required
 const FILE_NAME = /[\w\-.()]+\.(pdf|docx?|rtf|txt|odt)\b/gi;
 const HAS_FILE_NAME = /[\w\-.()]+\.(pdf|docx?|rtf|txt|odt)\b/i;
 const REMOVE_CTL = /\b(remove|delete)\b/i;
 // A file question's label: its own label, else the first plain text of its slot. Button text, file names and
 // uploaded items (anything beside a remove control) and status messages are never the question.
 const fileLabel = e => {
   const own = clean(e.labels && e.labels[0] ? e.labels[0].innerText : e.getAttribute('aria-label'));
   if (own) return own.slice(0, 160);
   let sec = null;
   for (let c = e.parentElement, i = 0; i < 8 && c; i++, c = c.parentElement) {
     if (c.querySelectorAll('input[type=file]').length > 1 || clean(c.innerText).length > 700) break;
     sec = c;
   }
   if (!sec) return '';
   const isRemove = b => REMOVE_CTL.test(clean(b.innerText || b.getAttribute('aria-label') || b.title));
   const w = sec.ownerDocument.createTreeWalker(sec, NodeFilter.SHOW_TEXT);
   for (let n; (n = w.nextNode());) {
     const t = clean(n.nodeValue), p = n.parentElement;
     if (t.replace(/[^a-z]/gi, '').length < 3 || !p || HAS_FILE_NAME.test(t)) continue;
     if (p.closest('button,[role=button],a,[aria-live],[role=status],[role=alert],script,style')) continue;
     let item = false;
     for (let a = p; a && a !== sec && !item; a = a.parentElement) item = [...a.querySelectorAll('button,[role=button],a')].some(isRemove);
     if (!item) { const h = p.closest('label,legend'); return clean(h ? h.innerText : t).slice(0, 160); }   // a label's own mark (*) stays in
   }
   return ''; };
 // A file question's slot: the tightest ancestor holding this file input and no other, with its text.
 const fileShown = (e, lab) => {   // -> {text, attached}: the attached file's name, else the slot's text minus the label
   if (e.files && e.files.length) return {text: [...e.files].map(f => f.name).join(', '), attached: true};
   let sec = null;
   for (let c = e.parentElement, i = 0; i < 8 && c; i++, c = c.parentElement) {
     if (c.querySelectorAll('input[type=file]').length > 1 || clean(c.innerText).length > 700) break;   // that text belongs to several slots
     sec = c;
   }
   if (sec) {   // uploaded files are listed beside the drop zone: a file name, or an item with a remove control
     const names = [...new Set(clean(sec.innerText).match(FILE_NAME) || [])];
     if (names.length) return {text: names.slice(0, 3).join(', '), attached: true};
     for (const b of sec.querySelectorAll('button,[role=button],a')) {
       if (!REMOVE_CTL.test(clean(b.innerText || b.getAttribute('aria-label') || b.title))) continue;
       for (let c = b.parentElement; c && c !== sec.parentElement; c = c.parentElement) {
         const t = clean(c.innerText).replace(clean(b.innerText), '').trim();
         if (t) return {text: t.slice(0, 120), attached: true};
       }
     }
   }
   for (let c = e.parentElement, i = 0; i < 3 && c; i++, c = c.parentElement) {
     if (c.querySelectorAll('input[type=file]').length > 1) break;
     let t = clean(c.innerText); if (lab) t = t.split(lab).join(' ');
     for (const l of e.labels || []) t = t.split(clean(l.innerText)).join(' ');
     t = clean(t); if (t) return {text: t.slice(0, 200), attached: false};
   }
   return {text: '', attached: false}; };
 const byKey = new Map();   // one question per radio group / checkbox group
 const SELC = /(^|[\s_-])(selected|active|checked|pressed|is-?selected|is-?active)([\s_-]|$)/i;
 const state = b => { for (const k of ['aria-pressed', 'aria-checked', 'aria-selected']) { const a = b.getAttribute(k); if (a === 'true' || a === 'false') return a === 'true'; }
   const ds = b.getAttribute('data-state'); if (ds) return /^(on|checked|active|selected)$/.test(ds);
   return SELC.test(b.className || '') ? true : null; };
 const isTop = window.top === window;
 for (const D of docs) {
   // QUESTIONS: fields, radio / checkbox groups and Yes / No button rows, each with its control ref(s)
   for (const e of D.querySelectorAll('input,select,textarea,button[aria-haspopup=listbox]')) {
     if (e.type === 'hidden') continue;
     if (isTop && e.closest && e.closest(CHROME) && !e.closest(AREA)) continue;
     const rc = /^(radio|checkbox)$/.test(e.type || '');
     if (rc ? !vis(e) && !(e.labels && [...e.labels].some(vis))   // custom radios hide the input and show its label
         : e.type === 'file' ? !vis(e) && !(e.parentElement && vis(e.parentElement))
         : !vis(e) || (e.tagName === 'INPUT' && !shownCtrl(e))) continue;   // a 1px transparent validation input is not a question
     let lab = (e.labels && e.labels[0] ? e.labels[0].innerText : (e.getAttribute('aria-label') || e.placeholder || e.name || '')).trim().replace(/\s+/g, ' ').slice(0, 60);
     const aid = e.getAttribute('data-automation-id') || e.getAttribute('data-testid') || '';
     if (!lab && aid) lab = aid;
     const trap = /robots? only|do not enter|beecatcher|honeypot/i.test(lab + ' ' + aid + ' ' + (e.name || ''));
     const secret = e.type === 'password';
     const combo = e.getAttribute('role') === 'combobox' || !!e.getAttribute('aria-autocomplete') || e.getAttribute('aria-haspopup') === 'listbox';
     const type = e.tagName === 'BUTTON' ? 'dropdown' : /^select/.test(e.type || '') ? 'select' : e.tagName === 'INPUT' && combo ? 'combobox' : (e.type || e.tagName.toLowerCase());
     const popup = !!(e.closest && e.closest('[role=dialog],[aria-modal=true]'));
     const inv = e.getAttribute('aria-invalid') === 'true';
     const ref = refOf(e);
     const base = {ref: ref, required: reqd(e), invalid: inv, popup: popup, trap: trap, options: []};
     if (e.type === 'radio' || (e.type === 'checkbox' && (() => { const g = e.closest('fieldset,[role=group]'); return g && g.querySelectorAll('input[type=checkbox]').length >= 2; })())) {
       const g = e.closest(e.type === 'radio' ? 'fieldset,[role=radiogroup]' : 'fieldset,[role=group]');
       const label = questionOf(e) || lab;
       const key = g || (e.type + '|' + (e.name || '') + '|' + label);
       let q = byKey.get(key);
       if (!q) { q = Object.assign({}, base, {ref: '', label: label, type: e.type, filled: false}); byKey.set(key, q); questions.push(q); }
       q.options.push({ref: ref, text: optText(e), selected: e.checked});
       q.filled = q.filled || e.checked; q.required = q.required || base.required; q.invalid = q.invalid || inv;
       if (withValues) q.value = q.options.filter(o => o.selected).map(o => o.text).join(', ');
       continue;
     }
     const fileInfo = e.type === 'file' ? fileShown(e, lab) : {text: '', attached: false}, fileName = fileInfo.text;
     const filled = e.type === 'file' ? fileInfo.attached || /\.\w{2,5}\b/.test(fileName) : e.tagName === 'BUTTON' ? !/^(select one|select|choose|--|)$/i.test((e.innerText || '').trim()) : e.type === 'checkbox' ? e.checked : (inMulti(e) ? shownVal(e).length > 0 : (e.value || '').length > 0 || shownVal(e).length > 0);
     const shown = secret || e.type === 'checkbox' ? '' : e.type === 'file' ? fileName : (e.tagName === 'SELECT' ? [...e.selectedOptions].map(o => clean(o.text)).join(', ') : clean(shownVal(e) || e.value).slice(0, 300));
     let label = e.type === 'file' ? (fileLabel(e) || questionOf(e, shown) || lab) : e.type === 'checkbox' ? clean((e.labels && e.labels[0] && e.labels[0].innerText) || questionOf(e)).slice(0, 160) : (questionOf(e, shown) || lab);
     if (trap) label += ' (TRAP FIELD: never fill)';
     const q = Object.assign({}, base, {label: label, type: type, filled: filled});
     if (e.tagName === 'SELECT') {   // a native select lists its own options; picking needs no ref
       q.multiple = e.multiple;
       q.options = [...e.options].slice(0, 200).map(o => ({ref: '', text: clean(o.text), selected: o.selected}));
     }
     if (withValues && !trap && !secret) q.value = e.type === 'checkbox' ? (e.checked ? 'checked' : 'unchecked') : shown;
     questions.push(q);
   }
   // A question answered by a row of plain buttons (Yes / No) instead of radios: question text and which one is selected.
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
     bs.forEach(x => choiceBtns.add(x));
     const opts = bs.map((x, i) => ({ref: refOf(x), text: clean(x.innerText), selected: st[i] === true ? true : anyKnown ? false : null}));
     const sel = opts.filter(o => o.selected).map(o => o.text);
     questions.push({ref: '', label: q, type: 'buttons', required: false, filled: anyKnown, invalid: false, popup: false, options: opts,
       value: withValues ? (sel.length ? sel.join(', ') : (anyKnown ? '' : '(selected state not shown)')) : undefined});
   }
   // CLICKABLES: action controls by default (buttons and button-like elements, anything in a form, dialog or main
   // area, every element of an embedded frame); other links are only counted. Location and role only, never words.
   for (const e of D.querySelectorAll(SEL)) {
     if (seen.has(e) || !vis(e) || (!plain && (choiceBtns.has(e) || e.matches('button[aria-haspopup=listbox]')))) continue;   // those are listed as questions
     const isField = e.tagName === 'INPUT' && !/^(submit|button|reset)$/i.test(e.type || '') || e.tagName === 'TEXTAREA' || e.tagName === 'SELECT';
     const t = ((isField ? '' : (e.innerText || e.value)) || e.getAttribute('aria-label') || e.title || '').trim().replace(/\s+/g, ' ').slice(0, 80);
     if (!t) continue;
     const href = (e.href || '').slice(0, 110);
     // links with the same text and target are listed once; buttons are kept per position (five YES/NO rows are five rows)
     const rr = e.getBoundingClientRect();
     const k = t + '|' + href + '|' + e.tagName + (href ? '' : '|' + Math.round(rr.left) + ',' + Math.round(rr.top));
     if (seen.has(k)) { seen.add(e); continue; }
     seen.add(e); seen.add(k);
     const role = e.getAttribute('role') || '';
     const linkLike = (e.tagName === 'A' || role === 'link') && role !== 'button' && !/button|btn/i.test(e.className || '');
     if (!showAll && isTop && linkLike && !(e.closest && e.closest(AREA))) { hidden++; continue; }
     buttons.push(Object.assign({ref: refOf(e), text: t, tag: e.tagName.toLowerCase(), href: href, disabled: !!e.disabled}, place(e)));
   }
   // OTHERS (--full): custom widgets the lists above miss, found from how the page marks them interactive (role, tabindex, onclick, pointer cursor), never from words.
   if (full) {
     const cursors = new Map();
     const isPtr = e => { if (!e) return false; if (!cursors.has(e)) cursors.set(e, getComputedStyle(e).cursor === 'pointer'); return cursors.get(e); };
     const listedAnc = e => { for (let a = e.parentElement; a; a = a.parentElement) if (seen.has(a)) return true; return false; };
     for (const e of D.querySelectorAll('*')) {
       if (others.length >= OTHERS_MAX) break;
       if (/^(html|body|head|script|style|input|select|textarea|option|optgroup)$/i.test(e.tagName) || seen.has(e) || choiceBtns.has(e) || e.matches('button[aria-haspopup=listbox]')) continue;
       const role = (e.getAttribute('role') || '').toLowerCase(), ti = e.getAttribute('tabindex'), ce = e.getAttribute('contenteditable');
       const ownRole = INTERACTIVE_ROLE.test(role), editable = ce === '' || ce === 'true';
       const own = ownRole || (ti !== null && +ti >= 0) || editable;
       const lbl = e.tagName === 'LABEL' && !e.control;   // labels of a native control are already listed with their question
       const sig = lbl || e.tagName === 'SUMMARY' || e.hasAttribute('onclick');
       const ptr = !own && !sig && isPtr(e) && !isPtr(e.parentElement);   // pointer here and not inherited from the parent
       if (!own && !sig && !ptr) continue;
       if (!shownCtrl(e)) continue;
       if (!ownRole && listedAnc(e)) continue;   // inside an element already listed
       const t = clean(e.innerText || e.getAttribute('aria-label') || e.title || e.getAttribute('placeholder')).slice(0, 80);
       if (!t && !role && !editable) continue;
       const st = ['aria-checked', 'aria-selected', 'aria-pressed', 'aria-expanded', 'aria-valuenow', 'aria-disabled']
         .filter(k => e.hasAttribute(k)).map(k => k.slice(5) + '=' + e.getAttribute(k)).join(' ');
       seen.add(e);
       others.push(Object.assign({ref: refOf(e), text: t || '(no text)', role: role || e.tagName.toLowerCase(), state: st}, place(e)));
     }
   }
   for (const e of D.querySelectorAll('[role=alert],[aria-live=assertive],[class*=error],[class*=Error],[class*=invalid-feedback],[data-automation-id*=error],[id*=error]')) {
     if (e.tagName === 'INPUT' || e.tagName === 'FORM' || !vis(e)) continue;
     const t = (e.innerText || '').replace(/\s+/g, ' ').trim();
     if (t && t.length <= 200 && !errors.includes(t) && !errors.some(x => x.includes(t))) errors.push(t);
   }
 }
 // what each field shows, for the answers file: groups with nothing chosen and secret fields are left out
 for (const q of questions) if (STAR.test(q.label)) { q.label = q.label.replace(STAR, ''); q.required = true; }
 const answers = withValues ? questions.filter(q => q.value !== undefined && !(/^(radio|checkbox)$/.test(q.type) && q.options.length && !q.value))
   .map(q => ({label: q.label, value: q.value, required: q.required, type: q.type})) : [];
 return {url: location.href, title: document.title, visibility: document.visibilityState, questions: questions.slice(0, 100), errors: errors.slice(0, 20), answers: answers.slice(0, 150), hidden: hidden,
   text: document.body ? document.body.innerText : '',
   scrollY: Math.round(scrollY), page_height: document.documentElement.scrollHeight, viewport_height: innerHeight,
   at_bottom: scrollY + innerHeight >= document.documentElement.scrollHeight - 2,
   ready: document.readyState, buttons: buttons.slice(0, 80), others: others};
}
