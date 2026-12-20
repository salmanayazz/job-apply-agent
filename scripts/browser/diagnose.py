#!/usr/bin/env python3
"""Capture debugging evidence for a failed listing into one folder. Standard library only; read-only on the page.

  diagnose.py --label company-slug [--note "what I was doing"] [--cmd "last command" --cmd-output "its output"]

Writes <run logs>/debug/<UTC time>_<label>/ containing:
  tabs.txt        open tabs (index, visibility, title, url)
  page.txt        cdp_dom.py --text --tabs: url, title, clickable elements, form fields (filled yes/no, never values), page text
  shot.png        screenshot of the visible tab
  note.txt        the note and the last command + output you pass in (secrets are masked)
and prints the folder path, which goes in the record's --detail and in your final JSON 'debug' field.
Never pass a password or resume text in --note or --cmd-output; known secret values are masked anyway.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)



def sh(*argv, timeout=60):
    try:
        p = subprocess.run([sys.executable] + list(argv), capture_output=True, text=True, timeout=timeout)
        return (p.stdout + p.stderr).strip()
    except Exception as e:
        return 'ERROR running %s: %s' % (argv[0], e)


def mask(text):
    try:
        import creds
        for kind in ('password', 'email'):
            for host in ('', 'example.com'):
                try:
                    v, _ = creds.resolve(kind, host)
                    if v and len(v) >= 4:
                        text = text.replace(v, '<%s masked>' % kind)
                except Exception:
                    pass
    except Exception:
        pass
    return re.sub(r'(?i)(password|passwd|secret|token)(\s*[=:]\s*)\S+', r'\1\2<masked>', text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--label', required=True)
    ap.add_argument('--note', default='')
    ap.add_argument('--cmd', default='')
    ap.add_argument('--cmd-output', default='')
    a = ap.parse_args()
    slug = re.sub(r'[^a-z0-9]+', '-', a.label.lower()).strip('-')[:40] or 'listing'
    d = os.path.join(config.RUN_LOGS, 'debug', '%s_%s' % (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'), slug))
    os.makedirs(d, exist_ok=True)
    open(d + '/tabs.txt', 'w').write(mask(sh(config.script('cdp_act.py'), 'tabs')) + '\n')
    open(d + '/page.txt', 'w').write(mask(sh(config.script('cdp_dom.py'), '--text', '--tabs')) + '\n')
    shot = sh(config.script('cdp_act.py'), 'shot', d + '/shot.png')
    open(d + '/note.txt', 'w').write(mask('NOTE: %s\nLAST COMMAND: %s\nLAST OUTPUT:\n%s\nSCREENSHOT: %s\n' % (a.note, a.cmd, a.cmd_output[-3000:], shot)))
    print(d)


if __name__ == '__main__':
    main()
