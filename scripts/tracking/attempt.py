#!/usr/bin/env python3
"""One folder per application attempt, so every listing a run touched can be reviewed later (ui/ reads these).

  attempt.py begin URL "Company - role" [RUN_LOG] [COUNTRY] [LOCATION]
                                 start a listing: its clock file, its answers file and its attempt (the pipeline does
                                 this before the applicant runs)
  attempt.py posting [--tab N]   save the open tab as this listing's job posting (the employer's page, never the
                                 aggregator's): posting.html (scripts stripped) and posting.txt (the job description text)
  attempt.py show                print the current attempt's meta.json
  attempt.py import              build attempts for every older run log line that has none (idempotent)

Folder: ~/run_logs/applications/<id>/ (env JOB_APPS_RECORDS), id = <start, compact ISO>_<12 hex of sha1(url key)>.
  meta.json     company, role, location, country, run (run log name), listing/posting/apply URLs, start and finish,
                status, reason, step, detail, debug_dir, fields_fixed, answers_file, review verdict and notes, audited
                (+ audited_by owner|claude, audited_at, audit_note); manual = applied by hand (scripts/tracking/manual.py)
  posting.html  posting.txt     from `attempt.py posting`
  resume.pdf    copy of the exact file uploaded as the resume (taken from the answers log when the outcome is recorded)
Written by: begin_listing (creates it), attempt.py posting, record.py write (finishes it). Never raises into callers.
"""
import datetime
import glob
import hashlib
import html
import json
import os
import re
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import answers  # noqa: E402

DIR = os.environ.get('JOB_APPS_RECORDS') or os.path.join(config.RUN_LOGS, 'applications')
RUN_LOGS = os.environ.get('JOB_APPS_RUN_LOGS') or config.RUN_LOGS
PORTFOLIO = os.environ.get('JOB_APPS_PORTFOLIO') or config.PORTFOLIO
CLOCK = os.path.join(config.SCRATCH, 'listing_clock')  # when the listing started (simplify_autofill.py reads it)
ID_RX = re.compile(r'^\d{8}T\d{6}Z_[0-9a-f]{12}$')
CA_LOC = re.compile(r'canada|(^|[ ,])(on|bc|qc|ab|ns|mb|sk|nb|nl|pe)$|ontario|british columbia|quebec|alberta|toronto|vancouver|'
                    r'montreal|ottawa|waterloo|calgary|edmonton|burnaby', re.I)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def ukey(u):
    """Same normalisation as record.url_key, without its checks."""
    return (u or '').strip().lower().split('#')[0].split('?')[0].rstrip('/')


def compact(iso):
    """2026-11-20T19:47:22Z -> 20261120T194722Z (missing parts are zeros; no input means now)."""
    d = re.sub(r'\D', '', iso or '') or time.strftime('%Y%m%d%H%M%S', time.gmtime())
    d = (d + '0' * 14)[:14]
    return '%sT%sZ' % (d[:8], d[8:])


def make_id(url_or_name, started):
    return '%s_%s' % (compact(started), hashlib.sha1(ukey(url_or_name).encode()).hexdigest()[:12])


def folder(aid):
    if not ID_RX.match(aid or ''):
        raise ValueError('bad attempt id: %r' % (aid,))
    return os.path.join(DIR, aid)


def write_json(path, obj):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix='.tmp')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load(aid):
    try:
        with open(os.path.join(folder(aid), 'meta.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(meta):
    d = folder(meta['id'])
    os.makedirs(d, exist_ok=True)
    write_json(os.path.join(d, 'meta.json'), meta)


def update(aid, **fields):
    m = load(aid)
    if m is None:
        return None
    m.update(fields)
    save(m)
    return m


def split_name(name):
    company, _, role = (name or '').partition(' - ')
    return company.strip(), role.strip()


def country_of(location):
    return 'CANADA' if CA_LOC.search((location or '').strip()) else 'US'


def run_name(run_log):
    return os.path.splitext(os.path.basename(run_log or ''))[0] if run_log else ''


def new_meta(aid, **f):
    m = {'id': aid, 'run': '', 'company': '', 'role': '', 'location': '', 'country': '', 'listing_url': '', 'url_key': '',
         'role_key': '', 'posting_url': '', 'apply_url': '', 'started': '', 'finished': '', 'minutes': None, 'status': 'IN PROGRESS',
         'reason': '', 'step': '', 'detail': '', 'debug_dir': '', 'fields_fixed': [], 'attempts': None, 'answers_file': '',
         'resume_from': '', 'verdict': 'unreviewed', 'notes': '', 'review_at': None,
         'audited': False, 'audited_by': None, 'audited_at': None, 'audit_note': ''}
    m.update({k: v for k, v in f.items() if v is not None})
    return m


def current_id():
    c = answers.current()
    return make_id(c['url'], c['started']) if c else None


# ---- writers ---------------------------------------------------------------------------------------------------------

def begin_listing(url, name, run_log='', country='', location=''):
    """Start a listing: the clock file, the answers file (answers.py) and the attempt folder. Returns the attempt id or None."""
    try:
        os.makedirs(os.path.dirname(CLOCK), exist_ok=True)
        with open(CLOCK, 'w') as f:
            f.write(str(time.time()))
    except OSError:
        pass
    return start(answers.set_current(url, name), run_log, country, location)


def start(c, run_log='', country='', location=''):
    """Create the attempt for the listing answers.set_current just started. Returns its id or None."""
    try:
        aid = make_id(c['url'], c['started'])
        company, role = split_name(c.get('name'))
        save(new_meta(aid, run=run_name(run_log), company=company, role=role, location=location,
                      country=(country or '').upper() or (country_of(location) if location else ''),
                      listing_url=c['url'], url_key=ukey(c['url']), started=c['started'],
                      answers_file=answers.path_for(c['url'], c['started'])))
        return aid
    except Exception:
        return None


def html_to_text(s):
    s = re.sub(r'(?is)<(script|style|noscript|svg|template)\b.*?</\1>', ' ', s)
    s = re.sub(r'(?is)<(nav|footer)\b.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|ul|ol|header)>', '\n', s)
    s = re.sub(r'(?i)<li\b[^>]*>', '\n- ', s)
    s = re.sub(r'(?s)<[^>]+>', ' ', s)
    s = html.unescape(s)
    s = re.sub(r'[ \t\r\f\v ]+', ' ', s)
    return re.sub(r'\n\s*\n+', '\n\n', re.sub(r' *\n *', '\n', s)).strip()


def page_url(page_html):
    m = re.search(r'''(?i)<base\b[^>]*\bhref=["']([^"']+)["']''', page_html[:5000])
    return html.unescape(m.group(1)) if m else ''


def store_posting(aid, page_html, url=None):
    d = folder(aid)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'posting.html'), 'w', encoding='utf-8') as f:
        f.write(page_html)
    with open(os.path.join(d, 'posting.txt'), 'w', encoding='utf-8') as f:
        f.write(html_to_text(page_html))
    return update(aid, posting_url=url or page_url(page_html), posting_at=now())


def cmd_posting(argv):
    aid = current_id()
    if not aid or load(aid) is None:
        print('ERROR: no listing started in the last 2 hours (the pipeline starts one before the applicant runs; '
              'by hand: attempt.py begin URL "Company - role")')
        return 1
    tab = argv[argv.index('--tab') + 1] if '--tab' in argv else None
    import browser
    fd, out = tempfile.mkstemp(suffix='.html')
    os.close(fd)
    try:
        code, msg = browser.dispatch('page_capture', ['--out', out] + (['--tab', tab] if tab is not None else []))
        if code != 0:
            print('ERROR: capture failed: %s' % msg.strip()[-300:])
            return 1
        page = open(out, encoding='utf-8', errors='replace').read()
    finally:
        os.unlink(out)
    url = page_url(page)
    if re.search(r'(^|\.)(jobright\.ai|linkedin\.com)$', browser.host_of(url) or ''):
        print('NOT SAVED: this tab is the aggregator listing (%s). Open the employer\'s own posting page (its job board '
              'or ATS) and run this again.' % url[:120])
        return 1
    m = store_posting(aid, page, url)
    text = open(os.path.join(folder(aid), 'posting.txt'), encoding='utf-8').read()
    print('saved the posting from %s (%d characters of text) for %s' % (url[:150], len(text), m.get('company') or aid))
    if len(text) < 400:
        print('note: little text on this page; if the job description is on another page of the site, open it and run this again')
    return 0


def _uploads(answers_file):
    try:
        rows = answers.read(answers_file)
    except OSError:
        return []
    return [r for r in rows if r.get('kind') == 'set' and r.get('cmd') == 'upload' and r.get('ok') is not False]


def resume_upload(answers_file):
    """Path of the file last uploaded as the resume, or None. Only uploads logged with their full path count."""
    ups = [r for r in _uploads(answers_file) if r.get('path')]
    pick = [r for r in ups if re.search(r'resume|\bcv\b|curriculum', r.get('label') or '', re.I)]
    pick = pick or [r for r in ups if re.search(r'resume|\bcv\b', os.path.basename(r['path']), re.I)]
    for r in reversed(pick):
        if os.path.isfile(r['path']):
            return r['path']
    return None


def finish(key, status, reason='', attempts=None, step='', detail='', debug_dir='', fields_fixed=None, apply_url='',
           run_log='', listing='', role_key='', company='', role=''):
    """Record the outcome on the current attempt (or a new one when this listing was never started, e.g. a prescreen
    skip). Returns the attempt id or None. Never raises."""
    try:
        c = answers.current()
        ts = now()
        m = None
        if c and ukey(c['url']) == key:  # the listing begin_listing started (its folder may predate attempt.py: make it)
            aid = make_id(c['url'], c['started'])
            company, role = split_name(c.get('name'))
            m = load(aid) or new_meta(aid, listing_url=c['url'], url_key=key, started=c['started'], company=company, role=role,
                                      answers_file=answers.path_for(c['url'], c['started']))
        if m is None:
            aid = make_id(key, ts)
            m = load(aid) or new_meta(aid, listing_url=key, url_key=key, started=ts)
        if not (m.get('company') and m.get('role')):
            co, ro = split_name(listing)
            m['company'] = m.get('company') or company or co
            m['role'] = m.get('role') or role or ro
        if role_key:
            m['role_key'] = role_key
            loc = role_key.split('|')[2] if role_key.count('|') >= 2 else ''
            m['location'] = m.get('location') or loc
            m['country'] = m.get('country') or (country_of(loc) if loc else '')
        if run_log and not m.get('run'):
            m['run'] = run_name(run_log)
        m.update(status=status, reason=reason, step=step, detail=detail, debug_dir=debug_dir, attempts=attempts,
                 fields_fixed=fields_fixed or [], finished=ts)
        if apply_url:
            m['apply_url'] = apply_url
        try:
            t0 = datetime.datetime.strptime(m['started'], '%Y-%m-%dT%H:%M:%SZ')
            m['minutes'] = round((datetime.datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ') - t0).total_seconds() / 60, 1)
        except (KeyError, ValueError):
            pass
        save(m)
        src = resume_upload(m.get('answers_file')) if m.get('answers_file') else None
        if src:
            shutil.copyfile(src, os.path.join(folder(aid), 'resume.pdf'))
            update(aid, resume_from=os.path.relpath(src, PORTFOLIO) if src.startswith(PORTFOLIO) else os.path.basename(src))
        return aid
    except Exception:
        return None


# ---- backfill --------------------------------------------------------------------------------------------------------

def run_start(name):
    """ISO start time from a run log name such as 2026-11-20T19-47-22Z, 20261119T083114Z or cron_run_20261111T1830Z."""
    d = re.sub(r'\D', '', name.split('T')[0][-10:])
    t = re.sub(r'\D', '', name.split('T', 1)[1]) if 'T' in name else ''
    if len(d) != 8:
        return ''
    t = (t + '000000')[:6]
    return '%s-%s-%sT%s:%s:%sZ' % (d[:4], d[4:6], d[6:], t[:2], t[2:4], t[4:])


def run_logs():
    out = []
    for p in sorted(glob.glob(os.path.join(RUN_LOGS, '*.jsonl'))):
        n = os.path.basename(p)
        if n == 'events.jsonl' or not re.match(r'^(cron_run_)?\d{4}-?\d{2}-?\d{2}T', n):
            continue
        out.append(p)
    return out


def _attempted(data_dir):
    by = {}
    try:
        for line in open(os.path.join(data_dir, 'attempted_jobs.txt'), encoding='utf-8', errors='ignore'):
            p = [x.strip() for x in line.split(' | ')]
            if len(p) >= 6:
                by.setdefault(ukey(p[1]), []).append(p)
    except FileNotFoundError:
        pass
    return by


def _answer_files():
    out = []
    for p in answers.files():
        rows = answers.read(p)
        if rows:
            out.append((ukey(rows[0].get('listing')), rows[0]['ts'], p))
    return out


def import_history(data_dir=None, legacy_ui=None):
    """Create an attempt for every run log line that has none. Returns the number created."""
    data_dir = data_dir or os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
    att = _attempted(data_dir)
    afiles = _answer_files()
    made = 0
    logs = sorted(run_logs(), key=lambda p: run_start(run_name(p)))
    starts = [run_start(run_name(p)) for p in logs]
    for i, p in enumerate(logs):
        run = run_name(p)
        t0 = starts[i]
        t1 = next((t for t in starts[i + 1:] if t > t0), '9999')  # a run's records fall before the next run starts
        last = {}
        for line in open(p, encoding='utf-8', errors='replace'):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict) or 'status' not in r:
                continue
            keys = r.get('keys')
            url = (keys.get('url') if isinstance(keys, dict) else (keys if isinstance(keys, str) and keys.startswith('http') else '')) or ''
            url = url if isinstance(url, str) else ''
            rk = (keys.get('role') if isinstance(keys, dict) else '') or ''
            ident = ukey(url) or (r.get('listing') or r.get('company') or '').lower()
            if ident:
                last[ident] = (r, ukey(url), rk)
        for ident, (r, key, rk) in last.items():
            if r.get('attempt') and load(r['attempt']):
                continue
            status = str(r.get('status') or '').upper()
            fin = ''
            for rec in att.get(key, []) if key else []:  # the record line written in this run with this status
                if rec[3] == status and (not t0 or t0 <= rec[0] < t1):
                    fin = rec[0]
                    break
            ans = next((a for a in afiles if key and a[0] == key and (not t0 or t0 <= a[1] < t1) and (not fin or a[1] <= fin)), None)
            started = ans[1] if ans else (fin or t0)
            aid = make_id(key or ident, started or t0)
            if load(aid):
                continue
            co, ro = split_name(r.get('listing') or '')
            loc = rk.split('|')[2] if rk.count('|') >= 2 else ''
            reason = r.get('reason') or ''
            m = new_meta(aid, run=run, company=co or r.get('company') or '', role=ro, location=loc,
                         country=country_of(loc) if loc else '', listing_url=key, url_key=key, role_key=rk,
                         started=started, finished=fin, status=status, reason=reason, step=r.get('step') or '',
                         detail=r.get('detail') or '', debug_dir=r.get('debug_dir') or '',
                         fields_fixed=r.get('fields_fixed') or r.get('fixed') or [],
                         answers_file=ans[2] if ans else '', imported=True)
            save(m)
            src = resume_upload(m['answers_file']) if m['answers_file'] else None
            if src:
                shutil.copyfile(src, os.path.join(folder(aid), 'resume.pdf'))
                update(aid, resume_from=os.path.relpath(src, PORTFOLIO) if src.startswith(PORTFOLIO) else os.path.basename(src))
            made += 1
    merge_legacy(data_dir, legacy_ui)
    return made


def merge_legacy(data_dir, legacy_ui=None):
    """Carry the old review UI's verdicts, notes and captures (ui/data/apps) over to the matching APPLIED attempt."""
    legacy = os.path.join(legacy_ui or os.environ.get('JOB_APPS_UI_DATA') or os.path.join(config.REPO, 'ui', 'data'), 'apps')
    if not os.path.isdir(legacy):
        return
    by_lid = {}
    try:
        for line in open(os.path.join(data_dir, 'applied_jobs.txt'), encoding='utf-8', errors='ignore'):
            p = [x.strip() for x in line.split('|')]
            if len(p) >= 5 and p[3].startswith('http'):
                by_lid[hashlib.sha1(p[3].encode()).hexdigest()[:12]] = ukey(p[4])
    except FileNotFoundError:
        return
    applied = {}
    for m in all_meta():
        if m.get('status') == 'APPLIED' and m.get('url_key'):
            applied[m['url_key']] = m
    for lid in os.listdir(legacy):
        try:
            old = json.load(open(os.path.join(legacy, lid, 'meta.json'), encoding='utf-8'))
        except (OSError, ValueError):
            continue
        m = applied.get(by_lid.get(lid, ''))
        if not m or m.get('legacy_merged'):
            continue
        d = folder(m['id'])
        if old.get('verdict') not in (None, 'unreviewed') or old.get('notes'):
            m['verdict'], m['notes'], m['review_at'] = old.get('verdict', 'unreviewed'), old.get('notes', ''), old.get('updated_at')
        page = os.path.join(legacy, lid, 'page.html')
        if os.path.exists(page) and not os.path.exists(os.path.join(d, 'posting.html')):
            shutil.copyfile(page, os.path.join(d, 'posting.html'))
            with open(os.path.join(d, 'posting.txt'), 'w', encoding='utf-8') as f:
                f.write(html_to_text(open(page, encoding='utf-8', errors='replace').read()))
            m['posting_url'] = m.get('posting_url') or old.get('url', '')
        res = os.path.join(legacy, lid, 'resume.pdf')
        if os.path.exists(res) and not os.path.exists(os.path.join(d, 'resume.pdf')):
            shutil.copyfile(res, os.path.join(d, 'resume.pdf'))
            m['resume_from'] = 'attached after the run (may not be the exact copy uploaded)'
        m['legacy_merged'] = True
        save(m)


def all_meta():
    out = []
    try:
        names = os.listdir(DIR)
    except FileNotFoundError:
        return out
    for n in names:
        if ID_RX.match(n):
            m = load(n)
            if m:
                out.append(m)
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'posting':
        sys.exit(cmd_posting(sys.argv[2:]))
    if cmd == 'begin' and len(sys.argv) >= 4:
        aid = begin_listing(*sys.argv[2:7])
        print('attempt %s' % (aid or 'NOT created'))
        sys.exit(0 if aid else 1)
    if cmd == 'show':
        aid = current_id()
        print(json.dumps(load(aid) if aid else None, indent=2, ensure_ascii=False))
        return
    if cmd == 'import':
        print('created %d attempts from older run logs' % import_history())
        return
    print(__doc__)
    sys.exit(2)


if __name__ == '__main__':
    main()
