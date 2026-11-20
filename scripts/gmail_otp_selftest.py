#!/usr/bin/env python3
"""Offline checks for gmail_otp.extract_codes (no network)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gmail_otp import extract_codes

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
sys.exit(1 if bad else 0)
