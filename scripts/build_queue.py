#!/usr/bin/env python3
# Builds the apply queue from Simplify (0d), Jobright CA/US (<24h, exact), and the Jobright GitHub backstop (Nov 07/08).
import re, os
S = '/home/hermes/scratch/'
H = '/home/hermes/job-apps/scripts/data/'

def urlkey(u):
    return u.strip().split('?')[0].lower().rstrip('/')

def norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()

def rolekey(c, t, l):
    return '|'.join(norm(x) for x in (c, t, l))

SWE = re.compile(r'software|\bswe\b|backend|back[- ]end|front[- ]?end|full[- ]?stack|platform|infrastructure|devops|\bsre\b|site reliability|devtools|dev tools|developer', re.I)
NOT_SWE = re.compile(r'\bqa\b|sdet|test engineer|testing|quality|validation|firmware|embedded|hardware|analyst|data engineer|research', re.I)
CA_LOC = re.compile(r'canada|,\s*(ON|BC|QC|AB|NS|MB|SK|NB|NL|PE)\b')

seen_url, seen_role = set(), set()
p = H + 'applied_jobs.txt'
if os.path.exists(p):
    for line in open(p, encoding='utf-8', errors='ignore'):
        f = [x.strip() for x in line.split('|')]
        if len(f) >= 6:
            seen_url.add(f[4].lower()); seen_role.add(f[5].lower())
p = H + 'attempted_jobs.txt'
if os.path.exists(p):
    for line in open(p, encoding='utf-8', errors='ignore'):
        f = [x.strip() for x in line.split('|')]
        if len(f) >= 3 and f[1]:
            seen_url.add(f[1].lower()); seen_role.add(f[2].lower())

rows = []
stats = {'raw': 0, 'not_swe': 0, 'dup': 0}

def add(company, title, location, url, posted, source):
    stats['raw'] += 1
    if not url or not company:
        return
    if not SWE.search(title) or NOT_SWE.search(title):
        stats['not_swe'] += 1
        return
    uk = urlkey(url)
    rk = rolekey(company, title, location)
    if uk in seen_url or rk in seen_role:
        stats['dup'] += 1
        return
    country = 'CANADA' if CA_LOC.search(location) else 'US'
    rows.append(dict(company=company, title=title, location=location, url=url,
                     posted=posted, source=source, country=country, uk=uk, rk=rk))

for line in open(S + 'simplify.tsv', encoding='utf-8', errors='ignore'):
    f = line.rstrip('\n').split('\t')
    if len(f) >= 5 and not f[0].startswith('#'):
        add(f[0], f[1], f[2], f[3], '2026-11-08T00:00Z', 'simplify')

for fn in ('ca.tsv', 'us.tsv'):
    for line in open(S + fn, encoding='utf-8', errors='ignore'):
        f = line.rstrip('\n').split('\t')
        if len(f) >= 7 and not f[0].startswith('#'):
            try:
                if float(f[5]) >= 24:
                    continue
            except ValueError:
                continue
            add(f[0], f[1], f[2], f[6], f[4], 'jobright-' + fn[:2])

last_co = ''
for line in open(S + 'gh_jobright.md', encoding='utf-8', errors='ignore'):
    if not line.startswith('|'):
        continue
    cells = [c.strip() for c in line.split('|')]
    if len(cells) < 6:
        continue
    m = re.search(r'\b(Nov 0[78])\b', line)
    if not m:
        continue
    co_m = re.search(r'\[([^\]]+)\]', cells[1])
    if co_m:
        last_co = co_m.group(1)
    t_m = re.search(r'\[([^\]]+)\]\((https?://[^)\s]+)\)', cells[2])
    if not t_m:
        continue
    day = '2026-11-08' if m.group(1) == 'Nov 08' else '2026-11-07'
    add(last_co, t_m.group(1), cells[3], t_m.group(2), day + 'T00:00Z', 'gh')

rows.sort(key=lambda r: r['posted'], reverse=True)
rows.sort(key=lambda r: 0 if r['country'] == 'CANADA' else 1)

out, used = [], set()
for r in rows:
    ck = norm(r['company'])
    if ck in used:
        stats['dup'] += 1
        continue
    used.add(ck)
    out.append(r)

with open('/home/hermes/scratch/queue.tsv', 'w', encoding='utf-8') as fh:
    for i, r in enumerate(out, 1):
        fh.write('\t'.join([str(i), r['country'], r['company'], r['title'], r['location'],
                            r['url'], r['posted'], r['source'], r['uk'], r['rk']]) + '\n')

print('raw=%d not_swe=%d dup_or_cap=%d queued=%d' % (stats['raw'], stats['not_swe'], stats['dup'], len(out)))
for i, r in enumerate(out, 1):
    print('%d|%s|%s|%s|%s|%s' % (i, r['country'], r['company'][:30], r['title'][:60], r['location'][:30], r['source']))
