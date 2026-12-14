#!/usr/bin/env python3
"""Offline checks for gmail_otp.extract_codes (no network)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
from gmail_otp import extract_codes, extract_links, extract_prefixed, site_of

CASES = [
    ('Your verification code', 'Your verification code is 482913. It expires in 10 minutes.', ['482913']),
    ('', 'Use code 123-456 to sign in.', ['123456']),
    ('', '847261 is your Workday verification code', ['847261']),
    ('Your code: 5521', '', ['5521']),
    ('', 'Your one-time passcode is\n\n  K7P2QX\n', ['K7P2QX']),
    ('Weekly digest', 'Call 555-123-4567. Order 99812345 shipped in 2024.', []),
    ('', 'Copyright 2026 Acme. Verification is required.', []),
]
bad = 0
for subj, body, want in CASES:
    got = extract_codes(subj, body)
    ok = got == want
    bad += not ok
    print('ok  ' if ok else 'FAIL', repr(body[:50] or subj), got, '' if ok else 'want %s' % want)

# Prefixed codes (IBM Security Verify: page shows 'V3844-', email 'V3844-123456', often far from any keyword).
PRE_CASES = [
    ('Verify your identity', 'Hello,\n\n\n\n\n\n      V3844-123456\n\n\n\nThis expires in 20 minutes.', [('V3844', '123456')]),
    ('', 'Use AB12 - 98765432 to continue', [('AB12', '98765432')]),
    ('', 'Call 555-123-4567, ref INV-2024, order 99812345.', []),
]
for subj, body, want in PRE_CASES:
    got = extract_prefixed(subj, body)
    ok = got == want
    bad += not ok
    print('ok  ' if ok else 'FAIL', repr(body[:50] or subj), got, '' if ok else 'want %s' % want)

# Verification links: only those on the application's own site are returned; trackers and other sites only by host.
WD = 'danaher.wd1.myworkdayjobs.com'
LINK_CASES = [
    ('html href with &amp;', '<a href="https://danaher.wd1.myworkdayjobs.com/en-US/Jobs/activate?token=ab12&amp;lang=en">Verify</a>', WD,
     ['https://danaher.wd1.myworkdayjobs.com/en-US/Jobs/activate?token=ab12&lang=en'], []),
    ('plain text link, trailing period', 'Confirm your email: https://careers.acme.com/verify/XYZ123.', 'jobs.acme.com',
     ['https://careers.acme.com/verify/XYZ123'], []),
    ('workday site domain counts as the same site', 'https://wd5.myworkdaysite.com/recruiting/acme/activate/q9', WD,
     ['https://wd5.myworkdaysite.com/recruiting/acme/activate/q9'], []),
    ('tracking redirect refused', '<a href="https://click.sendgrid.net/ls/click?verify=1&upn=abc">Verify</a>', WD,
     [], ['click.sendgrid.net']),
    ('link on another site refused', 'Verify: https://evil.example.org/verify?t=1', 'jobs.acme.com', [], ['evil.example.org']),
    ('unsubscribe and images ignored', 'https://careers.acme.com/unsubscribe?token=1 https://careers.acme.com/img/verify.png',
     'careers.acme.com', [], []),
    ('opaque same-site tracker with an action button (iCIMS)',
     '<img src="https://garmin.icims.com/icims2/servlet/icims2?module=x&amp;hashed=1"> <a href="https://tracking.icims.com/f/a/1jl4BR~~/AAIB5hA~/tVxE"'
     ' style="x"><span>Start Your Application</span></a> <img src="https://tracking.icims.com/q/cyq~~/AAIB/Ebq">',
     'careers-garmin.icims.com', ['https://tracking.icims.com/f/a/1jl4BR~~/AAIB5hA~/tVxE'], []),
    ('opaque link without an action label ignored', '<a href="https://careers.acme.com/x/7f3a">Our benefits</a>',
     'careers.acme.com', [], []),
    ('action label on another site refused', '<a href="https://click.mailer.net/a/9">Confirm your email</a>',
     'careers.acme.com', [], ['click.mailer.net']),
    ('look-alike domain refused', 'https://acme.com.verify-login.net/activate', 'careers.acme.com', [], ['acme.com.verify-login.net']),
]
for name, raw, site, want, want_off in LINK_CASES:
    got, off = extract_links(raw, site)
    ok = got == want and off == want_off
    bad += not ok
    print('ok  ' if ok else 'FAIL', name, got, off, '' if ok else 'want %s %s' % (want, want_off))
for host, want in (('jobs.bbc.co.uk', 'bbc.co.uk'), ('a.b.acme.com', 'acme.com'), ('acme.io', 'acme.io')):
    ok = site_of(host) == want
    bad += not ok
    print('ok  ' if ok else 'FAIL', 'site_of', host, site_of(host))

# poll(): returns at once on a hit, as soon as a NEW message arrives (even one without a code), else after the wait.
import time
import gmail_otp
gmail_otp.POLL_S = 0.2


def fake(script):
    calls = iter(script)
    def look():
        msgs, res = next(calls)
        gmail_otp.SEEN[:] = [{'id': i} for i in msgs]
        return res
    return look


for name, script, wait, want_res, max_s in (
        ('code already there: one look', [([b'1'], ['123456'])], 30, ['123456'], 0.5),
        ('new mail without a code ends the wait', [([b'1'], []), ([b'1'], []), ([b'2', b'1'], [])], 30, [], 2),
        ('code arrives on a later look', [([], []), ([b'3'], ['654321'])], 30, ['654321'], 2),
        ('nothing new: gives up after the wait', [([b'1'], [])] * 100, 1, [], 2)):
    del gmail_otp.SEEN[:]
    t = time.time()
    got = gmail_otp.poll(fake(script), wait)
    took = time.time() - t
    ok = got == want_res and took < max_s and (name[:7] != 'nothing' or took >= 0.9)
    bad += not ok
    print('ok  ' if ok else 'FAIL', 'poll:', name, got, '%.1fs' % took)
sys.exit(1 if bad else 0)
