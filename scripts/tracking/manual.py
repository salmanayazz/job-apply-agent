#!/usr/bin/env python3
"""Listings the owner applied to by hand, so no run applies to them again (the review UI's "Applied by hand").

  manual.py add --url URL [--company C --role R --location L] [--note TEXT] [--from-attempt ID] [--no-fetch]
  manual.py fetch --url URL        print the job details found at URL as JSON; records nothing

`add` records the listing as APPLIED the way a run does (attempted_jobs.txt and applied_jobs.txt, under the records
lock), so the dedupe skips it by URL key and by role key (company|title|location). It also uses up a pending reapply
request for it. It writes no metrics event, because the bot did not apply. It makes an attempt folder of its own (run
'manual', meta.manual = true) holding as much of the posting as can be fetched:
  - a Jobright listing (jobright.ai/jobs/info/<id>): the listing data (summary, responsibilities, qualifications,
    skills, benefits, company) as a readable page;
  - a Workday posting (*.myworkdayjobs.com/.../job/...): Workday's own JSON for the job (title, location, full
    description, dates); its company name is an internal entity name, so the company has to be given;
  - any other page: its schema.org JobPosting data (most job boards embed it: title, company, location, full
    description, dates, salary) when present, else the page itself with its scripts removed.
Pages that build their content with scripts may give little text; save those with `ui/review.py snapshot <id> --url`
(the agent browser; never during a run). Pages are fetched with curl; hosts that resolve to private addresses are refused.
With --from-attempt the listing, keys and saved posting of that attempt are used (the button on an attempt in the UI).
"""
import argparse
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import attempt  # noqa: E402
import record  # noqa: E402
import reapply  # noqa: E402

DATA = record.DATA
UA = 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0'
MAX_BYTES = 8 * 1024 * 1024
REASON = 'applied by hand by the owner'
_SCRIPT = re.compile(r'(?is)<script\b.*?</script\s*>|<script\b[^>]*/>')
_LDJSON = re.compile(r'''(?is)<script\b[^>]*type\s*=\s*["']?application/ld\+json["']?[^>]*>(.*?)</script\s*>''')


class Err(Exception):
    pass


# ---- fetching ----------------------------------------------------------------------------------------------------------

def _resolve(url):
    """(host, port, public IP) for an http(s) URL. Refuses hosts that resolve to private addresses: the UI server must
    not be made to fetch the LAN. The IP is then pinned for the request, so a second lookup cannot change it."""
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ('http', 'https') or not u.hostname:
        raise Err('not an http(s) URL: %r' % url[:100])
    port = u.port or (443 if u.scheme == 'https' else 80)
    try:
        infos = socket.getaddrinfo(u.hostname, port, proto=socket.IPPROTO_TCP)
    except OSError as e:
        raise Err('cannot resolve %s: %s' % (u.hostname, e))
    ips = [ipaddress.ip_address(i[4][0].split('%')[0]) for i in infos]
    bad = [ip for ip in ips if not ip.is_global]
    if bad or not ips:
        raise Err('%s resolves to a private address; refusing to fetch it' % u.hostname)
    return u.hostname, port, ips[0]


def get(url, accept='text/html,application/xhtml+xml,*/*;q=0.8', timeout=30):
    """(final URL, body text) over curl (some job boards refuse Python's HTTP client). Follows up to 5 redirects,
    checking each one. Raises Err."""
    fd, out = tempfile.mkstemp(suffix='.body')
    os.close(fd)
    try:
        for _ in range(6):
            host, port, ip = _resolve(url)
            pin = '%s:%d:%s' % (host, port, '[%s]' % ip if ip.version == 6 else ip)
            r = subprocess.run(['curl', '-s', '--proto', '=http,https', '-m', str(timeout), '--max-filesize', str(MAX_BYTES),
                                '--resolve', pin, '-A', UA, '-H', 'Accept: ' + accept, '-H', 'Accept-Language: en-US,en;q=0.8',
                                '--compressed', '-o', out, '-w', '%{http_code}\n%{redirect_url}\n%{content_type}', url],
                               capture_output=True, text=True, timeout=timeout + 10)
            if r.returncode:
                raise Err('could not fetch %s: curl exit %d %s' % (url[:120], r.returncode, r.stderr.strip()[:200]))
            code, redirect, ctype = (r.stdout.split('\n') + ['', '', ''])[:3]
            if code.startswith('3') and redirect:
                url = redirect
                continue
            if not code.startswith('2'):
                raise Err('could not fetch %s: HTTP %s' % (url[:120], code))
            m = re.search(r'charset=([\w-]+)', ctype or '', re.I)
            raw = open(out, 'rb').read()
            try:
                return url, raw.decode(m.group(1) if m else 'utf-8', 'replace')
            except LookupError:
                return url, raw.decode('utf-8', 'replace')
        raise Err('too many redirects from %s' % url[:120])
    except subprocess.TimeoutExpired:
        raise Err('timed out fetching %s' % url[:120])
    finally:
        os.unlink(out)


def _e(s):
    return html.escape(str(s or ''))


def _page(title, url, facts, sections):
    """A small self-contained HTML page: facts table plus titled sections (each a list of strings or an HTML string)."""
    rows = ''.join('<tr><th>%s</th><td>%s</td></tr>' % (_e(k), _e(v)) for k, v in facts if v not in (None, '', []))
    body = ''
    for head, content in sections:
        if not content:
            continue
        if isinstance(content, list):
            content = '<ul>%s</ul>' % ''.join('<li>%s</li>' % _e(x) for x in content if x)
        body += '<h2>%s</h2>%s' % (_e(head), content)
    return ('<!doctype html><html><head><meta charset="utf-8"><base href="%s" target="_blank"><title>%s</title>'
            '<style>body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#1c2330}'
            'th{text-align:left;padding:3px 14px 3px 0;color:#667085;vertical-align:top}h2{font-size:17px;margin-top:22px}'
            '</style></head><body><h1>%s</h1><p><a href="%s">%s</a></p><table>%s</table>%s</body></html>'
            % (_e(url), _e(title), _e(title), _e(url), _e(url), rows, body))


def _strs(v):
    if isinstance(v, list):
        return [re.sub(r'\s+', ' ', str(x)).strip() for x in v if x and not isinstance(x, (dict, list))]
    return []


def from_jobright(url):
    import screen_queue
    jr, page = screen_queue.fetch_jobright(url)
    if not jr:
        raise Err('Jobright returned no listing data for %s (removed, or rate limited: try again in a minute)' % url[:100])
    co = {}
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page or '', re.S)
    try:
        co = json.loads(m.group(1))['props']['pageProps']['dataSource'].get('companyResult') or {}
    except Exception:
        pass
    q = jr.get('qualifications') or {}
    company, role = co.get('companyName') or '', jr.get('jobTitle') or ''
    location = jr.get('jobLocation') or ', '.join(jr.get('jobLocations') or [])
    facts = [('Company', company), ('Role', role), ('Location', location), ('Work model', jr.get('workModel')),
             ('Employment type', jr.get('employmentType')), ('Seniority', jr.get('jobSeniority')),
             ('Posted (Jobright)', jr.get('publishTime')), ('Applicants (Jobright)', jr.get('applicantsCount')),
             ('Work authorization required', jr.get('isWorkAuthRequired')), ('H-1B sponsor', jr.get('isH1bSponsor')),
             ('Citizens only', jr.get('isCitizenOnly')), ('Clearance required', jr.get('isClearanceRequired')),
             ('Company size', co.get('companySize')), ('Industry', co.get('companyCategories')),
             ('Core skills', ', '.join(s.get('skill', '') for s in jr.get('jdCoreSkills') or [] if isinstance(s, dict)))]
    sections = [('Summary', '<p>%s</p>' % _e(jr.get('jobSummary')) if jr.get('jobSummary') else ''),
                ('Responsibilities', _strs(jr.get('coreResponsibilities'))),
                ('Required qualifications', _strs(q.get('mustHave'))),
                ('Preferred qualifications', _strs(q.get('preferredHave'))),
                ('Skills', _strs(jr.get('skillSummaries'))), ('Education', _strs(jr.get('educationSummaries'))),
                ('Benefits', _strs(jr.get('benefitsSummaries'))),
                ('Why join', '<p>%s</p>' % _e(jr.get('whyJoinUs')) if jr.get('whyJoinUs') else ''),
                ('About the company', '<p>%s</p>' % _e(co.get('companyDesc')) if co.get('companyDesc') else '')]
    return {'company': company, 'role': role, 'location': location, 'posting_url': url, 'source': 'jobright listing data',
            'html': _page('%s - %s' % (company, role), url, facts, sections),
            'facts': {k: v for k, v in facts if v not in (None, '', [])}}


def _job_postings(node):
    if isinstance(node, list):
        for x in node:
            yield from _job_postings(x)
    elif isinstance(node, dict):
        t = node.get('@type')
        if t == 'JobPosting' or (isinstance(t, list) and 'JobPosting' in t):
            yield node
        for k in ('@graph', 'mainEntity', 'itemListElement'):
            if k in node:
                yield from _job_postings(node[k])


def _name(v):
    if isinstance(v, dict):
        return v.get('name') or ''
    if isinstance(v, list):
        return ', '.join(filter(None, (_name(x) for x in v)))
    return str(v or '')


_REGIONS = {
    'alberta': 'AB', 'british columbia': 'BC', 'manitoba': 'MB', 'new brunswick': 'NB', 'newfoundland and labrador': 'NL',
    'nova scotia': 'NS', 'ontario': 'ON', 'prince edward island': 'PE', 'quebec': 'QC', 'québec': 'QC', 'saskatchewan': 'SK',
    'alabama': 'AL', 'alaska': 'AK', 'arizona': 'AZ', 'arkansas': 'AR', 'california': 'CA', 'colorado': 'CO',
    'connecticut': 'CT', 'delaware': 'DE', 'florida': 'FL', 'georgia': 'GA', 'hawaii': 'HI', 'idaho': 'ID', 'illinois': 'IL',
    'indiana': 'IN', 'iowa': 'IA', 'kansas': 'KS', 'kentucky': 'KY', 'louisiana': 'LA', 'maine': 'ME', 'maryland': 'MD',
    'massachusetts': 'MA', 'michigan': 'MI', 'minnesota': 'MN', 'mississippi': 'MS', 'missouri': 'MO', 'montana': 'MT',
    'nebraska': 'NE', 'nevada': 'NV', 'new hampshire': 'NH', 'new jersey': 'NJ', 'new mexico': 'NM', 'new york': 'NY',
    'north carolina': 'NC', 'north dakota': 'ND', 'ohio': 'OH', 'oklahoma': 'OK', 'oregon': 'OR', 'pennsylvania': 'PA',
    'rhode island': 'RI', 'south carolina': 'SC', 'south dakota': 'SD', 'tennessee': 'TN', 'texas': 'TX', 'utah': 'UT',
    'vermont': 'VT', 'virginia': 'VA', 'washington': 'WA', 'west virginia': 'WV', 'wisconsin': 'WI', 'wyoming': 'WY',
    'district of columbia': 'DC'}


def _region(r):
    r = (r or '').strip()
    return _REGIONS.get(r.lower(), r)


def _place(loc):
    """'City, ST' like the listings the bot reads, so the role key (company|title|location) can match theirs."""
    locs = loc if isinstance(loc, list) else [loc]
    out = []
    for l in locs:
        a = l.get('address') if isinstance(l, dict) else None
        if isinstance(a, dict):
            out.append(', '.join(x for x in (a.get('addressLocality'), _region(_name(a.get('addressRegion')))) if x)
                       or _name(a.get('addressCountry')))
        elif isinstance(a, str):
            out.append(a)
        elif isinstance(l, dict) and l.get('name'):
            out.append(l['name'])
    return '; '.join(x for x in out if x)


def _salary(s):
    if not isinstance(s, dict):
        return str(s or '')
    v = s.get('value')
    if isinstance(v, dict):
        amount = v.get('value') or '-'.join(str(v[k]) for k in ('minValue', 'maxValue') if v.get(k) is not None)
        return ' '.join(str(x) for x in (s.get('currency'), amount, v.get('unitText') and 'per ' + v['unitText'].lower()) if x)
    return ' '.join(str(x) for x in (s.get('currency'), v) if x)


def from_page(url):
    final, page = get(url)
    jp = None
    for m in _LDJSON.finditer(page):
        try:
            jp = next(_job_postings(json.loads(html.unescape(m.group(1)) if '&quot;' in m.group(1) else m.group(1))), None)
        except ValueError:
            jp = None
        if jp:
            break
    if jp and jp.get('description'):
        company, role = _name(jp.get('hiringOrganization')), str(jp.get('title') or '')
        location = _place(jp.get('jobLocation'))
        if not location and jp.get('jobLocationType'):
            location = 'Remote'
        facts = [('Company', company), ('Role', role), ('Location', location),
                 ('Employment type', _name(jp.get('employmentType'))), ('Posted', jp.get('datePosted')),
                 ('Apply by', jp.get('validThrough')), ('Salary', _salary(jp.get('baseSalary'))),
                 ('Job id', _name(jp.get('identifier')) if isinstance(jp.get('identifier'), dict) else jp.get('identifier'))]
        desc = _SCRIPT.sub('', html.unescape(jp['description']) if '&lt;' in jp['description'] else jp['description'])
        if not re.search(r'<[a-z][^>]*>', desc):
            desc = '<p>%s</p>' % _e(desc).replace('\n', '<br>')
        return {'company': company, 'role': role, 'location': location, 'posting_url': final,
                'source': 'the page\'s JobPosting data', 'html': _page('%s - %s' % (company, role), final, facts,
                                                                         [('Description', desc)]),
                'facts': {k: v for k, v in facts if v not in (None, '', [])}}
    page = _SCRIPT.sub('', page)
    page = re.sub(r'(?i)<meta[^>]+http-equiv=["\']?(content-security-policy|refresh)[^>]*>', '', page)
    base = '<base href="%s" target="_blank">' % _e(final)
    page = re.sub(r'(?i)(<head[^>]*>)', lambda m: m.group(1) + base, page, count=1) if re.search(r'(?i)<head[^>]*>', page) else base + page
    t = re.search(r'(?is)<title[^>]*>(.*?)</title>', page)
    return {'company': '', 'role': '', 'location': '', 'posting_url': final, 'source': 'the page itself',
            'title': html.unescape(t.group(1)).strip() if t else '', 'html': page, 'facts': {}}


WORKDAY = re.compile(r'^https://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)/job/(.+?)(?:/apply.*)?/?$')


def from_workday(url):
    """Workday's page is a script shell; its own JSON for the job has the description."""
    m = WORKDAY.match(url.split('?')[0].split('#')[0])
    tenant, site, path = m.group(1), m.group(3), m.group(4)
    api = 'https://%s.%s.myworkdayjobs.com/wday/cxs/%s/%s/job/%s' % (tenant, m.group(2), tenant, site, path)
    _, body = get(api, accept='application/json')
    try:
        d = json.loads(body)
        info = d['jobPostingInfo']
    except (ValueError, KeyError):
        raise Err('Workday had no job data for this posting (closed or removed?): %s' % body[:150])
    role, location = info.get('title') or '', info.get('location') or ''
    org = (d.get('hiringOrganization') or {}).get('name') or ''
    country = (info.get('country') or {}).get('descriptor') or ''
    facts = [('Role', role), ('Location', location), ('Country', country), ('Hiring entity (Workday)', org),
             ('Time type', info.get('timeType')), ('Remote type', info.get('remoteType')), ('Posted', info.get('startDate')),
             ('Apply by', info.get('endDate')), ('Requisition id', info.get('jobReqId')), ('Open', info.get('canApply'))]
    page_url = info.get('externalUrl') or url
    # the company is left for the owner to type: Workday's hiring entity is an internal name ("1400 Acme Canada Inc.")
    # and a wrong company makes a role key the dedupe cannot match
    return {'company': '', 'role': role, 'location': location, 'posting_url': page_url, 'source': 'Workday job data',
            'html': _page(role, page_url, facts, [('Description', _SCRIPT.sub('', info.get('jobDescription') or ''))]),
            'facts': {k: v for k, v in facts if v not in (None, '', [])}}


def fetch_details(url):
    """Job details found at URL: {company, role, location, posting_url, source, html, text, facts}. Raises Err."""
    url = (url or '').strip()
    _resolve(url)
    if re.search(r'jobright\.ai/jobs/info/[0-9a-f]{24}', url):
        d = from_jobright(url)
    elif WORKDAY.match(url):
        d = from_workday(url)
    else:
        d = from_page(url)
    d['text'] = attempt.html_to_text(d['html'])
    return d


# ---- recording ---------------------------------------------------------------------------------------------------------

def add(url='', company='', role='', location='', note='', from_attempt='', fetch=True):
    """Record a listing as applied by hand. Returns the new attempt's meta. Raises Err."""
    src = attempt.load(from_attempt) if from_attempt else None
    if from_attempt and src is None:
        raise Err('no such attempt: %s' % from_attempt)
    src = src or {}
    url = (url or src.get('listing_url') or src.get('url_key') or '').strip()
    try:
        key = record.url_key(src.get('url_key') or url)
    except SystemExit as e:
        raise Err(str(e).replace('ERROR: ', ''))
    details, fetch_error = None, ''
    src_dir = attempt.folder(from_attempt) if from_attempt else None
    have_posting = bool(src_dir and os.path.exists(os.path.join(src_dir, 'posting.html')))
    if fetch and not have_posting:
        try:
            details = fetch_details(src.get('posting_url') or url)
        except Err as e:
            fetch_error = str(e)
    d = details or {}
    company = (company or src.get('company') or d.get('company') or '').strip()
    role = (role or src.get('role') or d.get('role') or '').strip()
    location = (location or src.get('location') or d.get('location') or '').strip()
    if not (company and role):
        raise Err('company and role are needed (they make the role key the dedupe uses) and could not be read from the '
                  'page%s; type them in' % (': ' + fetch_error if fetch_error else ''))
    rk = src.get('role_key') or record.role_key('%s|%s|%s' % (company, role, location))
    ts = attempt.now()
    aid = attempt.make_id(key, ts)
    with record.Locked():
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, 'attempted_jobs.txt'), 'a', encoding='utf-8') as f:
            f.write('%s | %s | %s | APPLIED | 1 | %s\n' % (ts, key, rk, REASON))
        have = [l for l in record.read_lines(os.path.join(DATA, 'applied_jobs.txt'))
                if len(l.split(' | ')) >= 5 and l.split(' | ')[4].strip() == key]
        if not have:
            with open(os.path.join(DATA, 'applied_jobs.txt'), 'a', encoding='utf-8') as f:
                f.write('%s | %s | %s | %s | %s | %s\n' % (ts, record.clean(company), record.clean(role), record.clean(url) or key,
                                                           key, rk))
        reapply.done(key, aid, locked=True)
    m = attempt.new_meta(aid, run='manual', company=company, role=role, location=location,
                         country=src.get('country') or (attempt.country_of(location) if location else ''),
                         listing_url=src.get('listing_url') or url, url_key=key, role_key=rk,
                         posting_url=src.get('posting_url') or '', apply_url=src.get('apply_url') or '', started=ts,
                         finished=ts, status='APPLIED', reason=REASON, attempts=1, manual=True, from_attempt=from_attempt or '',
                         notes=note or '', details=d.get('facts') or {}, details_source=d.get('source') or '',
                         fetch_error=fetch_error, audited=True, audited_by='owner', audited_at=ts,
                         audit_note='applied by hand, nothing for the bot to check')
    attempt.save(m)
    if have_posting:
        for n in ('posting.html', 'posting.txt', 'resume.pdf'):
            if os.path.exists(os.path.join(src_dir, n)):
                shutil.copyfile(os.path.join(src_dir, n), os.path.join(attempt.folder(aid), n))
    elif details:
        attempt.store_posting(aid, details['html'], details['posting_url'])
    return attempt.load(aid)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('add')
    p.add_argument('--url', default='')
    for f in ('--company', '--role', '--location', '--note', '--from-attempt'):
        p.add_argument(f, default='')
    p.add_argument('--no-fetch', action='store_true')
    p = sub.add_parser('fetch'); p.add_argument('--url', required=True)
    a = ap.parse_args()
    try:
        if a.cmd == 'add':
            if not (a.url or a.from_attempt):
                raise Err('give --url or --from-attempt')
            m = add(a.url, a.company, a.role, a.location, a.note, a.from_attempt, not a.no_fetch)
            print('recorded as applied by hand: %s - %s (attempt %s)%s' % (m['company'], m['role'], m['id'],
                  '; fetch failed: ' + m['fetch_error'] if m.get('fetch_error') else ''))
        else:
            d = fetch_details(a.url)
            d.pop('html')
            print(json.dumps(d, indent=2, ensure_ascii=False))
    except Err as e:
        print('ERROR: %s' % e)
        sys.exit(1)


if __name__ == '__main__':
    main()
