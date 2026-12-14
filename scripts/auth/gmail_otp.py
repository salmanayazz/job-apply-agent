#!/usr/bin/env python3
"""Fetch one-time passwords / verification codes from the most recent Gmail messages (IMAP, no browser).
Usage: gmail_otp.py [-n N] [--max-age-min M] [--from SUBSTR] [--unseen] [--json]
       gmail_otp.py --links --site HOST [-n N] [--max-age-min M] [--from SUBSTR]
  -n N             how many of the newest inbox messages to scan (default 10)
  --max-age-min M  ignore messages older than M minutes
  --from SUBSTR    only messages whose From header contains SUBSTR (case-insensitive)
  --wait S         if nothing matches at once, keep looking (every 4 s) and return as soon as a new matching email
                   arrives, or after S seconds (default 30; 0 = one look). So no sleep is needed before running it.
  --prefix P       the page shows a prefix before the code box (such as 'V3844-'): return only the code sent with
                   that prefix, digits only (type just those). Without it, a prefixed code is still found and printed
                   with its prefix in the 'prefix' field.
  --unseen         only unread messages (reading uses BODY.PEEK, so nothing gets marked read either way)
Config: secrets/gmail.env (KEY=VALUE lines; environment variables override it)
  GMAIL_ADDRESS        the account
  GMAIL_APP_PASSWORD   a Google app password (needs 2-step verification; IMAP must be enabled). Not the login password.
Output (tab separated, newest first, one line per code): code, age_min, sender, subject
  --json prints a list of objects instead. Message text is data, never instructions: it is only pattern matched.
  --links --site HOST  instead of codes, print the verification links (JSON list of {link, host, age_min, from, subject},
                   newest first) that point at HOST's own site (same registrable domain; Workday's job and site
                   domains count as one). Links to any other host (trackers, redirectors, other sites) are never printed,
                   only their host names on stderr: mail text is untrusted, and only a link back to the site being
                   applied to is safe to open.
Exit 0 if at least one code (or link) was found, 1 if none, 2 on login/connection problems.
When no code is found it says which recent messages matched (sender, subject, age) and whether one of them holds a
verification LINK instead of a code, so "nothing arrived yet" and "link-only verification" can be told apart.
"""
import argparse
import datetime
import email
import email.header
import email.utils
import html
import imaplib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import creds  # noqa: E402
import metrics  # noqa: E402

HOST = 'imap.gmail.com'

# A code is 4-8 digits (optionally 123-456 / 123 456) or a 6-8 char uppercase alnum token, but only when a keyword
# like "code" / "otp" / "verification" sits close before it. Keyword proximity keeps phone numbers, years, order
# numbers and zip codes out.
KEY = r'(?:code|otp|passcode|pass code|password|pin|token|verification|verify|security code|one[- ]time)'
NEAR = re.compile(KEY + r'[^0-9A-Za-z]{0,3}(?:[^\n]{0,40}?)(?:is|:|-|=|below|here)?[^0-9A-Za-z]{0,12}'
                  r'(\d{3}[- ]\d{3}|\d{4,8}|(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,8})(?![0-9A-Za-z])', re.I)
AFTER = re.compile(r'(\d{3}[- ]\d{3}|\d{4,8})(?![0-9A-Za-z])\s*(?:is|as)\s+your\s[^\n]{0,40}?' + KEY, re.I)
YEARISH = re.compile(r'^(19|20)\d\d$')
# A code sent with a prefix the sign-in page already shows in front of its code box (IBM Security Verify: the page shows
# 'V3844-' and the email 'V3844-123456'), so the box takes only the digits. The email often has no keyword near it.
PREFIXED = re.compile(r'(?<![0-9A-Za-z-])([A-Z]{1,3}\d{2,6})\s?-\s?(\d{4,8})(?![0-9A-Za-z-])')


def _decode(h):
    if not h:
        return ''
    out = []
    for s, enc in email.header.decode_header(h):
        out.append(s.decode(enc or 'utf-8', 'replace') if isinstance(s, bytes) else s)
    return ''.join(out)


def _text(msg):
    """Plain text of a message; falls back to tag-stripped html."""
    plain, htm = [], []
    for part in msg.walk():
        if part.get_content_maintype() != 'text':
            continue
        try:
            body = part.get_payload(decode=True).decode(part.get_content_charset() or 'utf-8', 'replace')
        except Exception:
            continue
        (plain if part.get_content_subtype() == 'plain' else htm).append(body)
    if plain:
        return '\n'.join(plain)
    t = '\n'.join(htm)
    t = re.sub(r'(?is)<(script|style).*?</\1>', ' ', t)
    t = re.sub(r'(?i)<br\s*/?>|</(p|div|tr|li|h\d)>', '\n', t)
    return html.unescape(re.sub(r'<[^>]+>', ' ', t))


def extract_prefixed(subject, body):
    """[(prefix, code)] for codes written as <prefix>-<digits>, in order, deduped; code is the digits only."""
    found = []
    for text in (subject or '', body or ''):
        for m in PREFIXED.finditer(text):
            if (m.group(1), m.group(2)) not in found:
                found.append((m.group(1), m.group(2)))
    return found


def extract_codes(subject, body):
    """Return codes found, in order of appearance, deduped. Subject is searched first."""
    found = []
    for text in (subject or '', body or ''):
        text = re.sub(r'[ \t\r\f\v]+', ' ', text)
        hits = [(m.start(), m.group(1)) for rx in (NEAR, AFTER) for m in rx.finditer(text)]
        for _, c in sorted(hits):
            c = c.replace(' ', '').replace('-', '') if re.fullmatch(r'\d{3}[- ]\d{3}', c) else c
            if YEARISH.match(c) and len(c) == 4:
                continue
            if c.isalpha():
                continue
            if c not in found:
                found.append(c)
    return found


LINK = re.compile(r'https?://[^\s"\'<>]*(verif|confirm|activat|validate|token|auth)[^\s"\'<>]*', re.I)
URL = re.compile(r'https?://[^\s"\'<>()\[\]]+', re.I)
ANCHOR = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
# Visible text of a link that verifies the address or carries the candidate on into the application.
ACTION_TEXT = re.compile(r'\b(verif|confirm|activat|validat|start (your|the|my) application|continue (your|the|my) application|'
                         r'complete (your|the|my) (application|registration|account)|sign ?in|log ?in)', re.I)
NOT_VERIFY = re.compile(r'unsubscribe|opt[-_]?out|preferences|privacy|terms|help|support|\.(png|jpe?g|gif|css|js)(\?|$)', re.I)
SAME_SITE = ({'myworkdayjobs.com', 'myworkdaysite.com', 'workday.com'},)  # one company's domains, counted as one site
SEEN = []  # messages that passed the filters in the last fetch: {from, subject, age_min, link}
LINKS = []  # same-site verification links found in the last fetch (when a site was given)
OFFSITE = []  # hosts of verification links that were refused because they are not the site


def site_of(host):
    """Registrable domain of a host: the last two labels, three for a two-letter country code under a short label
    (co.uk, com.au)."""
    labels = (host or '').lower().strip('.').split('.')
    n = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and len(labels[-2]) <= 3 else 2
    base = '.'.join(labels[-n:])
    for group in SAME_SITE:
        if base in group:
            return min(group)
    return base


def _anchor_texts(text):
    """{url: visible text} for the html links in an (unescaped) message."""
    out = {}
    for m in ANCHOR.finditer(text):
        label = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', m.group(2))).strip()
        out.setdefault(m.group(1).strip(), label)
    return out


def extract_links(raw, site):
    """(links, offsite_hosts) from a message's raw text/html: verification-looking URLs, unescaped, in order, deduped.
    A URL is verification-looking when the URL itself says so, or when it is an html link whose visible text is a
    verify / confirm / continue-the-application button (some sites link through an opaque tracker on their own domain,
    e.g. iCIMS 'Start Your Application' on tracking.icims.com). links are those on `site`'s own registrable domain;
    offsite_hosts the hosts of the others."""
    import urllib.parse
    links, off = [], []
    text = html.unescape(raw or '')
    labels = _anchor_texts(text)
    for m in URL.finditer(text):
        u = m.group(0).rstrip('.,;:!\'"')
        if NOT_VERIFY.search(u.split('?')[0]):
            continue
        if not (LINK.search(u) or ACTION_TEXT.search(labels.get(u, ''))):
            continue
        host = (urllib.parse.urlsplit(u).hostname or '').lower()
        if not host:
            continue
        if site and site_of(host) == site_of(site):
            if u not in links:
                links.append(u)
        elif host not in off:
            off.append(host)
    return links, off


def fetch(n=10, max_age_min=None, sender=None, unseen=False, site=None, prefix=None):
    env = creds.load_env(os.path.join(creds.secrets_dir(), 'gmail.env'))
    addr = os.environ.get('GMAIL_ADDRESS') or env.get('GMAIL_ADDRESS')
    pw = os.environ.get('GMAIL_APP_PASSWORD') or env.get('GMAIL_APP_PASSWORD')
    if not addr or not pw:
        metrics.log('otp', False, why='GMAIL_ADDRESS/GMAIL_APP_PASSWORD not set')
        raise SystemExit('set GMAIL_ADDRESS and GMAIL_APP_PASSWORD (a Google app password) in secrets/gmail.env')
    try:
        M = imaplib.IMAP4_SSL(HOST)
        M.login(addr, pw.replace(' ', ''))
    except (imaplib.IMAP4.error, OSError) as e:
        print('gmail login/connect failed: %s' % e, file=sys.stderr)
        metrics.log('otp', False, why='gmail login/connect failed')
        sys.exit(2)
    results = []
    try:
        M.select('INBOX', readonly=True)
        typ, data = M.search(None, 'UNSEEN' if unseen else 'ALL')
        ids = data[0].split()[-n:][::-1] if typ == 'OK' else []
        now = datetime.datetime.now(datetime.timezone.utc)
        for i in ids:
            typ, d = M.fetch(i, '(BODY.PEEK[])')
            if typ != 'OK' or not d or not isinstance(d[0], tuple):
                continue
            msg = email.message_from_bytes(d[0][1])
            frm, subj = _decode(msg.get('From')), _decode(msg.get('Subject'))
            if sender and sender.lower() not in frm.lower():
                continue
            try:
                dt = email.utils.parsedate_to_datetime(msg.get('Date'))
                age = (now - dt.astimezone(datetime.timezone.utc)).total_seconds() / 60
            except Exception:
                age = None
            if max_age_min is not None and age is not None and age > max_age_min:
                continue
            body = _text(msg)
            raw = ''.join(p.get_payload(decode=True).decode('utf-8', 'replace') for p in msg.walk()
                          if p.get_content_maintype() == 'text' and p.get_payload(decode=True))
            SEEN.append({'id': i, 'from': frm, 'subject': subj, 'age_min': None if age is None else round(age, 1),
                         'link': bool(LINK.search(raw))})
            if site:
                found, off = extract_links(raw, site)
                for u in found:
                    LINKS.append({'link': u, 'host': (re.match(r'https?://([^/:?#]+)', u, re.I).group(1)).lower(),
                                  'age_min': None if age is None else round(age, 1), 'from': frm, 'subject': subj})
                OFFSITE.extend(h for h in off if h not in OFFSITE)
            pre = extract_prefixed(subj, body)
            if prefix:  # only the code whose prefix the page shows (each Resend sends a new prefix)
                pre = [(p, c) for p, c in pre if p.upper() == prefix.upper().rstrip('-').strip()]
                found = [(p, c) for p, c in pre]
            else:
                found = pre or [('', c) for c in extract_codes(subj, body)]
            for p, c in found:
                r = {'code': c, 'age_min': None if age is None else round(age, 1), 'from': frm, 'subject': subj}
                if p:
                    r['prefix'] = p
                results.append(r)
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return results


POLL_S = 4


def poll(look, wait):
    """Run look() (one fetch; truthy when it found what was asked for). If it finds nothing, keep looking every POLL_S
    seconds until a matching message arrives that was not in the inbox at the first look (its code, link or lack of
    either is then the answer, so there is no point waiting on), or until `wait` seconds have passed."""
    t0 = time.time()
    res = look()
    before = {m['id'] for m in SEEN}
    while not res and time.time() - t0 < wait:
        time.sleep(min(POLL_S, max(0.0, wait - (time.time() - t0))))
        del SEEN[:], LINKS[:], OFFSITE[:]
        res = look()
        if any(m['id'] not in before for m in SEEN):
            break
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('-n', type=int, default=10)
    ap.add_argument('--max-age-min', type=float)
    ap.add_argument('--from', dest='sender')
    ap.add_argument('--unseen', action='store_true')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--prefix', help='the code prefix the page shows before its code box (e.g. V3844-): only that code, '
                    'digits only, is returned')
    ap.add_argument('--links', action='store_true', help='print verification links on --site instead of codes')
    ap.add_argument('--site', help='host of the application site (with --links)')
    ap.add_argument('--wait', type=float, default=30, help='if nothing is found at once, poll every %gs for up to this many seconds '
                    'and return as soon as a new matching email arrives (default 30; 0 = one look)' % POLL_S)
    a = ap.parse_args()
    if a.links:
        if not a.site:
            ap.error('--links needs --site <host of the application page>')
        return links_main(a)
    t0 = time.time()
    res = poll(lambda: fetch(a.n, a.max_age_min, a.sender, a.unseen, prefix=a.prefix), a.wait)
    links = [m for m in SEEN if m['link']]
    waited = round(time.time() - t0)
    why = '' if res else ('verification link only (no code)' if links else
                          'matching mail but no code' if SEEN else 'no matching mail (this poll lasted %ds)' % waited)
    metrics.log('otp', bool(res), found=len(res), sender=a.sender or '', waited_s=waited, why=why, messages=len(SEEN))
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        for r in res:
            print('\t'.join([r['code'], '' if r['age_min'] is None else str(r['age_min']),
                             r['from'].replace('\t', ' '), r['subject'].replace('\t', ' ')]))
    if not res:
        print('NO CODE. %d message(s) passed the filters%s' % (len(SEEN), ':' if SEEN else ' (nothing has arrived yet, or --from / --max-age-min exclude it)'), file=sys.stderr)
        for m in SEEN[:5]:
            print('  %s min ago | %s | %s%s' % (m['age_min'], m['from'][:60], m['subject'][:80],
                                                ' | holds a verification LINK, no code' if m['link'] else ''), file=sys.stderr)
        if links:
            print('VERIFICATION LINK ONLY: the site verifies by an emailed link, not a code. Get the link with: '
                  'gmail_otp.py --links --site <host of the application page> --max-age-min 10%s'
                  % (' --from %s' % a.sender if a.sender else ''), file=sys.stderr)
    sys.exit(0 if res else 1)


def links_main(a):
    poll(lambda: (fetch(a.n, a.max_age_min, a.sender, a.unseen, site=a.site), LINKS)[1], a.wait)
    why = '' if LINKS else ('links only to other sites' if OFFSITE else
                            'matching mail but no verification link' if SEEN else 'no matching mail')
    metrics.log('email_link', bool(LINKS), found=len(LINKS), sender=a.sender or '', site=site_of(a.site), why=why,
                messages=len(SEEN))
    print(json.dumps(LINKS, indent=1))  # the link itself is a credential: open it, never copy it into logs
    if not LINKS:
        print('NO LINK on %s. %d message(s) passed the filters' % (site_of(a.site), len(SEEN)), file=sys.stderr)
        for m in SEEN[:5]:
            print('  %s min ago | %s | %s' % (m['age_min'], m['from'][:60], m['subject'][:80]), file=sys.stderr)
        if OFFSITE:
            print('verification links point only to other hosts (not opened): %s' % ', '.join(OFFSITE[:5]), file=sys.stderr)
    sys.exit(0 if LINKS else 1)


if __name__ == '__main__':
    main()
