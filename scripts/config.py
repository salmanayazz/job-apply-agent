#!/usr/bin/env python3
"""Paths and settings every script shares, and the import setup for the scripts/ subfolders.

Each script starts with

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
    import config  # noqa: E402

which (1) puts every scripts/ subfolder on sys.path, so modules import each other by bare name wherever they
live (`import browser`, `import record`), and (2) reads the repo's .env file (KEY=VALUE lines; a variable already
set in the environment wins). .env.example lists the settings people change; every path below can also be
overridden (JOB_APPS_DATA_DIR, JOB_APPS_RUN_LOGS, ...), which the selftests use to keep away from the real data.

Relative paths in .env are relative to the repo root; ~ is expanded.

  config.py            print the resolved settings
  config.py get KEY    print one of them (e.g. `config.py get SECRETS_DIR`)
"""
import os
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(SCRIPTS)
# The script folders, in the order a bare module name is looked up.
GROUPS = ('browser_interaction', 'auth', 'tracking', 'job_sources', 'resume', 'agent')
for _g in reversed(GROUPS):
    _p = os.path.join(SCRIPTS, _g)
    if _p not in sys.path:
        sys.path.insert(0, _p)


def load_env(path):
    """KEY=VALUE lines into os.environ (setdefault: the real environment wins). # comments, blank lines,
    `export ` prefixes and surrounding quotes are allowed. A missing file is fine."""
    try:
        lines = open(path, encoding='utf-8').read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip()
        if k.startswith('export '):
            k = k[7:].strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in '"\'':
            v = v[1:-1]
        os.environ.setdefault(k, v)


ENV_FILE = os.environ.get('JOB_APPS_ENV') or os.path.join(REPO, '.env')
load_env(ENV_FILE)


def path(key, default):
    """A path setting: the environment (or .env) value, else default; ~ expanded, relative to the repo root."""
    v = os.path.expanduser(os.environ.get(key) or default)
    return os.path.normpath(v if os.path.isabs(v) else os.path.join(REPO, v))


DATA_DIR = path('JOB_APPS_DATA_DIR', 'data')                         # records, reapply queue, Discord channel list
SECRETS_DIR = path('JOB_APPS_SECRETS_DIR', 'secrets')                # jobs.env, job_host.env, site_passwords.txt
PORTFOLIO = path('JOB_APPS_PORTFOLIO', 'professional-portfolio')     # resume.tex, resume.pdf, applicant_profile.txt
RUN_LOGS = path('JOB_APPS_RUN_LOGS', '~/run_logs')                   # run logs, answers/, applications/, debug/, events.jsonl
SCRATCH = path('JOB_APPS_SCRATCH', '~/scratch')                      # per-run working files (queue.tsv, listing clock, screenshots)
CACHE_DIR = path('JOB_APPS_CACHE', '~/.cache/job-apps')              # browser daemon sockets and logs
LOCK = path('JOB_APPS_LOCK', '~/.jobs.lock')                         # records lock file
VENV = path('JOB_APPS_VENV', '.venv')                                # the venv with invisible-playwright
FIREFOX_PROFILE = path('JOB_APPS_PROFILE', '~/firefox-agent')        # the agent Firefox profile
CHROME_PROFILE = path('JOB_APPS_CHROME_PROFILE', '~/chrome-agent')   # the Discord-reading Chrome profile
DISPLAY = os.environ.get('JOB_APPS_DISPLAY', ':2')                   # the X/VNC display the browsers show on


def script(name):
    """Absolute path of a file in one of the script folders (e.g. 'cdp_act.py', 'find.js')."""
    for g in GROUPS:
        p = os.path.join(SCRIPTS, g, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError('no %s in any of scripts/{%s}' % (name, ','.join(GROUPS)))


def use_venv(front=False):
    """Add the venv's site-packages to sys.path (for invisible_playwright, websocket-client), so plain
    `python3 script.py` works without activating the venv. front=True puts it ahead of the system packages."""
    sp = os.path.join(VENV, 'lib', 'python%d.%d' % sys.version_info[:2], 'site-packages')
    if os.path.isdir(sp) and sp not in sys.path:
        sys.path.insert(0, sp) if front else sys.path.append(sp)


SETTINGS = ('REPO', 'ENV_FILE', 'DATA_DIR', 'SECRETS_DIR', 'PORTFOLIO', 'RUN_LOGS', 'SCRATCH', 'CACHE_DIR', 'LOCK',
            'VENV', 'FIREFOX_PROFILE', 'CHROME_PROFILE', 'DISPLAY')

if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'get' and sys.argv[2] in SETTINGS:
        print(globals()[sys.argv[2]])
    elif len(sys.argv) == 1:
        for k in SETTINGS:
            print('%-16s %s' % (k, globals()[k]))
    else:
        sys.exit('usage: config.py [get %s]' % '|'.join(SETTINGS))
