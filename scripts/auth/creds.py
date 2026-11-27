#!/usr/bin/env python3
"""Per-site portal credentials. This module NEVER prints a password.

Files, in the secrets folder (config.SECRETS_DIR: <repo>/secrets, or $JOB_APPS_SECRETS_DIR):
  jobs.env            JOB_EMAIL=...   and   JOB_PASSWORD=...   (JOB_PASSWORD is the DEFAULT password)
  site_passwords.txt  one line per site:   site = password

Matching: a site entry matches a page host when the host equals the entry or ends with "." + entry
(a subdomain match). "myworkdayjobs.com" therefore covers every Workday tenant, such as
ciena.wd3.myworkdayjobs.com. If several entries match, the most specific (longest) one wins.
A host with no matching entry uses the default password. The same lookup is used for signing in,
for creating an account, and for any "confirm password" field.

Usage:
  creds.py which HOST_OR_URL    say which entry would be used (the entry name only)
  creds.py list                 list the site entries, and whether the default password and email exist
  creds.py check                validate both files; exit code 1 if there are errors
"""
import os
import sys
from urllib.parse import urlparse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)


def secrets_dir():
    d = os.environ.get('JOB_APPS_SECRETS_DIR')
    return d if d else config.SECRETS_DIR


def norm_site(s):
    """Reduce a host, URL, 'host:port' or '*.host' to a bare lowercase host name."""
    s = (s or '').strip().lower()
    if '://' in s:
        s = urlparse(s).hostname or ''
    s = s.split('/')[0]
    if s.count(':') == 1:
        s = s.split(':')[0]
    s = s.strip('.')
    if s.startswith('*.'):
        s = s[2:]
    return s.strip('.')


def _unquote(v):
    if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
        return v[1:-1]
    return v


def load_env(path):
    out = {}
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                out[k.strip()] = _unquote(v.strip())
    except FileNotFoundError:
        pass
    return out


def load_sites():
    """Return (sites, errors, warnings). sites maps a normalised site name to its password."""
    path = os.path.join(secrets_dir(), 'site_passwords.txt')
    sites, errors, warnings = {}, [], []
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return sites, errors, warnings
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            errors.append('line %d: no "=" (expected: site = password)' % n)
            continue
        site, pw = line.split('=', 1)
        site, pw = norm_site(site), _unquote(pw.strip())
        if not site:
            errors.append('line %d: the site name is empty' % n)
            continue
        if not pw:
            errors.append('line %d (%s): the password is empty' % (n, site))
            continue
        if '.' not in site:
            warnings.append('line %d: "%s" has no dot, so it would match only a host with exactly that name' % (n, site))
        if site in sites:
            warnings.append('line %d (%s): duplicate site, this later line wins' % (n, site))
        sites[site] = pw
    return sites, errors, warnings


def matches(host, sites):
    """All entries that match host, most specific first."""
    h = norm_site(host)
    hits = [s for s in sites if h == s or h.endswith('.' + s)]
    return sorted(hits, key=lambda s: (s.count('.'), len(s)), reverse=True)


def lookup(host):
    """Return (password, entry_name). entry_name is the matched site entry, or 'default'."""
    sites, _errors, _warnings = load_sites()
    hits = matches(host, sites)
    if hits:
        return sites[hits[0]], hits[0]
    pw = load_env(os.path.join(secrets_dir(), 'jobs.env')).get('JOB_PASSWORD')
    if not pw:
        raise RuntimeError('no site entry matches %r and JOB_PASSWORD (the default password) is not set in jobs.env' % host)
    return pw, 'default'


def email():
    e = load_env(os.path.join(secrets_dir(), 'jobs.env')).get('JOB_EMAIL')
    if not e:
        raise RuntimeError('JOB_EMAIL is not set in jobs.env')
    return e


def resolve(kind, host):
    """Return (value, human_label) for kind 'email' or 'password'."""
    if kind == 'email':
        return email(), 'JOB_EMAIL'
    pw, entry = lookup(host)
    if entry == 'default':
        return pw, 'the default password'
    return pw, "the site entry '%s'" % entry


def _cmd_which(arg):
    host = norm_site(arg)
    sites, _e, _w = load_sites()
    hits = matches(host, sites)
    if hits:
        print("host %s -> uses the site entry '%s'" % (host or '(none)', hits[0]))
        if len(hits) > 1:
            print('  less specific entries that also match: ' + ', '.join(hits[1:]))
    else:
        has_default = bool(load_env(os.path.join(secrets_dir(), 'jobs.env')).get('JOB_PASSWORD'))
        print('host %s -> no site entry matches; uses the default password (%s)' % (
            host or '(none)', 'set' if has_default else 'NOT SET'))


def _cmd_list():
    sites, errors, warnings = load_sites()
    env = load_env(os.path.join(secrets_dir(), 'jobs.env'))
    print('site entries (%d):' % len(sites))
    for s in sorted(sites):
        print('  ' + s)
    print('default password (JOB_PASSWORD): ' + ('set' if env.get('JOB_PASSWORD') else 'NOT SET'))
    print('email (JOB_EMAIL): ' + ('set' if env.get('JOB_EMAIL') else 'NOT SET'))
    for e in errors:
        print('ERROR ' + e)
    for w in warnings:
        print('warning ' + w)


def _cmd_check():
    sites, errors, warnings = load_sites()
    env = load_env(os.path.join(secrets_dir(), 'jobs.env'))
    if not env.get('JOB_EMAIL'):
        errors.append('JOB_EMAIL is not set in jobs.env')
    if not env.get('JOB_PASSWORD'):
        errors.append('JOB_PASSWORD (the default password) is not set in jobs.env')
    for name in ('jobs.env', 'site_passwords.txt'):
        p = os.path.join(secrets_dir(), name)
        if os.path.exists(p) and os.stat(p).st_mode & 0o077:
            warnings.append('%s is readable by other users; run chmod 600 on it' % name)
    print('%d site entries; default password %s; email %s' % (
        len(sites), 'set' if env.get('JOB_PASSWORD') else 'NOT SET', 'set' if env.get('JOB_EMAIL') else 'NOT SET'))
    for e in errors:
        print('ERROR ' + e)
    for w in warnings:
        print('warning ' + w)
    return 1 if errors else 0


def main(argv):
    if len(argv) >= 3 and argv[1] == 'which':
        _cmd_which(argv[2])
        return 0
    if len(argv) == 2 and argv[1] == 'list':
        _cmd_list()
        return 0
    if len(argv) == 2 and argv[1] == 'check':
        return _cmd_check()
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
