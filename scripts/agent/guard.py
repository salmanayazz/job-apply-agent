#!/usr/bin/env python3
"""Limits on what the agents see and send, enforced in code (page text can carry instructions; these hold whatever a
model is told).

  scrub(text)              replace every known secret value with [secret] (tool results pass through it)
  url_problem(url, state)  why the browser may not open a URL, or '' (http(s) only; no private network; only the
                           listing, a site this listing already visited, or a URL the current page links to)
  value_problem(value)     why a value may not be typed into a page, or '' (ID and card numbers)

Secrets are the values in the secrets folder's files (KEY=VALUE lines and `site = password` lines) and the
environment variables whose names say key, token, password, secret or webhook. Email addresses are not secrets here:
the forms show them.
"""
import os
import re
import sys
import threading
from urllib.parse import urlparse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

MIN_SECRET = 6
SECRET_ENV = re.compile(r'KEY|TOKEN|PASSWORD|PASSWD|SECRET|WEBHOOK', re.I)
EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[a-z]{2,}$', re.I)
_cache = {'stamp': None, 'values': []}
_lock = threading.Lock()


def _files():
    d = os.environ.get('JOB_APPS_SECRETS_DIR') or config.SECRETS_DIR
    try:
        return sorted(os.path.join(d, f) for f in os.listdir(d)
                      if not f.endswith('.example') and os.path.isfile(os.path.join(d, f)))
    except OSError:
        return []


def _parse(path):
    """The values of KEY=VALUE and `site = value` lines."""
    out = []
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' in line:
                    out.append(line.split('=', 1)[1].strip().strip('"\''))
    except OSError:
        pass
    return out


def secret_values():
    """Every known secret value, longest first (re-read when a secrets file changes)."""
    files = _files()
    stamp = tuple((f, os.path.getmtime(f)) for f in files if os.path.exists(f))
    with _lock:
        if _cache['stamp'] != stamp:
            vals = [v for f in files for v in _parse(f)]
            vals += [v for k, v in os.environ.items() if SECRET_ENV.search(k)]
            keep = {v for v in vals if len(v) >= MIN_SECRET and not EMAIL.match(v)}
            _cache.update(stamp=stamp, values=sorted(keep, key=len, reverse=True))
        return list(_cache['values'])


def scrub(text):
    """text with every known secret value replaced by [secret]."""
    if not text:
        return text
    text = str(text)
    for v in secret_values():
        if v in text:
            text = text.replace(v, '[secret]')
    return text


# ---- websites ---------------------------------------------------------------------------------------------------------

PRIVATE_HOST = re.compile(r'^(localhost|.*\.localhost|.*\.local|0\.0\.0\.0|127\.\d+\.\d+\.\d+|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|'
                          r'172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|169\.254\.\d+\.\d+|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+|\[.*\]|::1?)$', re.I)


def site_of(host):
    """Registrable domain of a host (the same rule the email tools use)."""
    import gmail_otp
    return gmail_otp.site_of(host)


def host_of(url):
    try:
        return (urlparse(url).hostname or '').lower()
    except ValueError:
        return ''


def url_problem(url, visited=(), linked=None, listing=''):
    """'' when the browser may open url, else why not. visited: sites (registrable domains) this listing already
    opened. linked(url) -> True when the current page links to it (asked only when the other rules do not allow it).
    listing: the listing URL, always allowed."""
    u = str(url or '').strip()
    if u == listing and u:
        return ''
    p = urlparse(u)
    if p.scheme not in ('http', 'https'):
        return 'only http and https pages may be opened'
    host = host_of(u)
    if not host or PRIVATE_HOST.match(host):
        return 'local and private-network addresses are blocked'
    if site_of(host) in set(visited):
        return ''
    if linked and linked(u):
        return ''
    return ('%s is not a site this application has visited and the current page does not link to it; open it from a '
            'link on the page' % host)


# ---- values typed into pages --------------------------------------------------------------------------------------------

DIGITS = re.compile(r'\d')
ID_LIKE = re.compile(r'^[\d\s./-]+$')


def luhn(digits):
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d) * (2 if alt else 1)
        total += n - 9 if n > 9 else n
        alt = not alt
    return total % 10 == 0


def value_problem(value, allowed=''):
    """'' when value may be typed into a page, else why not: a number shaped like an SSN, SIN or other national ID
    (9 digits) or a card number (13 to 19 digits passing the Luhn check). allowed: text (the profile) whose
    numbers the owner put there on purpose."""
    v = str(value or '').strip()
    digits = ''.join(DIGITS.findall(v))
    if v and v in (allowed or ''):
        return ''
    if ID_LIKE.match(v) and len(digits) == 9:
        return 'refused: looks like a national ID number (SSN or SIN); these are never given before an offer'
    if ID_LIKE.match(v) and 13 <= len(digits) <= 19 and luhn(digits):
        return 'refused: looks like a card number'
    return ''
