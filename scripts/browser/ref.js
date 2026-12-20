// Gives an element its stable ref (attribute data-agent-ref="eN") and returns it; an element that has one keeps it.
// Shared by dom.js and cdp_act.py (both paste this function in place of __REF_OF__).
// The counter starts at a random number per page load, so a ref from an earlier page does not name a new element.
e => { let r = e.getAttribute('data-agent-ref');
  if (!r) { window.__agentRefN = window.__agentRefN || (1000 + Math.floor(Math.random() * 89000)); r = 'e' + (window.__agentRefN++); e.setAttribute('data-agent-ref', r); }
  return r; }
