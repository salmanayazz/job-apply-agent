#!/usr/bin/env python3
"""Tailor the resume to one posting: the tools the resume tailoring agents (prompts/resume_tailor_prompt.md for Hermes, prompts/pipeline_tailor_prompt.md for the pipeline) work with.

  resume_tailor.py posting <listing URL>      print the posting text (title, summary, responsibilities, qualifications) read over curl
  resume_tailor.py variants                   list the bullets that are versions of the same statement
  resume_tailor.py courses                    print the course names the resume may use, with the transcript codes behind them
  resume_tailor.py transcript                 print the transcript's courses (code, name, grade), to check a course was taken
  resume_tailor.py start <URL key>            make the working folder with a copy of resume.tex (or reset it); prints the folder
  resume_tailor.py validate <folder>          check every rule, compile, check the page; PASS writes the go-ahead (out/GO), FAIL removes it
  resume_tailor.py pdf <URL key> "Mon YYYY"   the tailored resume showing that graduation date (built here); exit 3 if there is none

The tailored copy is professional-portfolio/tailored/<slug of the URL key>/resume.tex; `validate` compiles it to out/resume.pdf. Only three places of the master may
differ in it (anything else is a FAIL and nothing is compiled):
  - the Coursework line in Education (one line of text, never wrapped onto a second line in the PDF; only the owner's course
    names from applicant_profile.txt, never a transcript title);
  - Projects: lines commented or uncommented (toggled), and projects, or bullets within their project, reordered; never
    retyped, added, removed, or moved to another project;
  - Technical Skills: items removed, reordered, or brought back from anywhere in resume.tex (comments included);
    nothing that resume.tex does not mention anywhere may appear. Lines (`\\textbf{Label}{: a, b}`) may be added, merged
    or removed, but each needs at least 2 skills and must fit on one line of the PDF.
A tailored copy is used only after `validate` printed PASS for exactly this text; any later edit withdraws the go-ahead.
resume.tex itself is never changed. The graduation date is not the tailoring agent's to change: `pdf` sets it afterwards.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import portfolio  # noqa: E402
import resume_variant as rv  # noqa: E402

ROOT = os.path.join(portfolio.DIR, 'tailored')
TARGET_FILL = 0.95  # below this the page is reported as UNDERFILLED (a warning, not a failure)
SECTION = re.compile(r'^\s*\\section\{([^}]*)\}')
COURSEWORK = re.compile(r'^\s*\\resumeItem\{\\textbf\{Coursework:\}.*\}\s*(%.*)?$')


def slug(key):
    base = re.sub(r'[^a-z0-9]+', '-', re.sub(r'^https?://', '', key.lower())).strip('-')[:60]
    return '%s-%s' % (base, hashlib.sha1(key.lower().encode()).hexdigest()[:8])


def folder_of(key):
    return os.path.join(ROOT, slug(key))


def read(p):
    return open(p, encoding='utf-8').read()


def sections(lines):
    """Index of each active \\section line by name (a commented-out section does not count)."""
    out = {}
    for i, l in enumerate(lines):
        m = SECTION.match(l)
        if m and m.group(1) not in out:
            out[m.group(1)] = i
    return out


def untoggle(line):
    """A line without its comment marker, so a commented line and the same line uncommented compare equal."""
    return re.sub(r'^(\s*)(%\s?)+', r'\1', line).strip()


def skill_items(lines):
    """The skill names on the active lines of a Technical Skills block."""
    items = []
    for l in lines:
        l = re.sub(r'(?<!\\)%.*', '', l)
        m = re.search(r'\\textbf\{[^}]*\}\{:\s*(.*?)\}?\s*(\\\\)?\s*$', l)
        if m:
            items += [x.strip(' {}') for x in m.group(1).split(',') if x.strip(' {}')]
    return items


def skill_lines(lines):
    """[(label, [items])] for the active skill lines of a Technical Skills block."""
    out = []
    for l in lines:
        l = re.sub(r'(?<!\\)%.*', '', l)
        m = re.search(r'\\textbf\{([^}]*)\}\{:\s*(.*?)\}?\s*(\\\\)?\s*$', l)
        if m:
            out.append((m.group(1).strip(), [x.strip(' {}') for x in m.group(2).split(',') if x.strip(' {}')]))
    return out


def course_names():
    """{lowercase name: ('Name | Other name', codes)} from the 'Course names' section of applicant_profile.txt."""
    try:
        t = read(portfolio.PROFILE)
    except FileNotFoundError:
        return {}
    m = re.search(r'(?ms)^## Course names.*?\n(.*?)(?=^## |\Z)', t)
    out = {}
    for l in (m.group(1).splitlines() if m else []):
        r = re.match(r'-\s*(.+?)\s*=\s*(.+?)\s*(\(.*)?$', l)
        if r:
            names = [x.strip() for x in r.group(1).split('|')]
            for n in names:
                out[n.lower()] = (' | '.join(names), r.group(2))
    return out


def coursework_items(tex):
    for l in tex.splitlines():
        if COURSEWORK.match(l):
            body = re.sub(r'(?<!\\)%.*', '', l)
            body = re.sub(r'^\s*\\resumeItem\{\\textbf\{Coursework:\}', '', body).rstrip().rstrip('}')
            return [x.strip() for x in body.split(',') if x.strip()]
    return None


def project_blocks(lines):
    """(before, {heading key: (head, bullets, tail)}, order, after) of a Projects section.
    Comment markers are ignored, so a commented project is the same project. Free-text comments (banners) are ignored."""
    code = [untoggle(l) for l in lines]
    code = [c for c in code if c.startswith('\\') or c.startswith('{')]
    before, after, blocks, cur = [], [], {}, None
    order = []
    for c in code:
        if c.startswith('\\resumeProjectHeading'):
            cur = [c]
            order.append(cur)
        elif c.startswith('\\resumeSubHeadingListEnd'):
            after.append(c)
        elif cur is None:
            before.append(c)
        else:
            cur.append(c)
    for blk in order:
        key = next((x for x in blk[1:] if x.startswith('{')), blk[0])
        head = [x for x in blk if not x.startswith('\\resumeItem{')]
        bullets = sorted(x for x in blk if x.startswith('\\resumeItem{'))
        # the heading lines up to the list start belong to the heading; the list end to the tail
        blocks[key] = (tuple(head), tuple(bullets))
    return before, blocks, [next((x for x in blk[1:] if x.startswith('{')), blk[0]) for blk in order], after


def project_problems(pa, pb):
    ba, bb = project_blocks(pa), project_blocks(pb)
    bad = []
    if ba[0] != bb[0] or ba[3] != bb[3]:
        bad.append('the lines around the projects (list start or end) changed')
    for k in ba[1]:
        if k not in bb[1]:
            bad.append('project missing (never delete a project, comment it out): %s' % k[:60])
    for k in bb[1]:
        if k not in ba[1]:
            bad.append('project that is not in resume.tex (retyped heading?): %s' % k[:60])
    for k in ba[1]:
        if k in bb[1]:
            (ha, xa), (hb, xb) = ba[1][k], bb[1][k]
            if ha != hb:
                bad.append('the heading or list lines of project "%s" changed' % k[:40])
            for x in set(xa) ^ set(xb):
                bad.append('bullet %s in project "%s": %s' % ('is retyped or moved to another project' if x in xb else 'missing', k[:30], x[:70]))
            if len(xa) != len(xb):
                bad.append('project "%s" has %d bullets, resume.tex %d: comment bullets out, never add or remove them' % (k[:30], len(xb), len(xa)))
    if len(ba[2]) != len(bb[2]):
        bad.append('a project is duplicated or removed')
    return bad


STOP = set('a an the and or of to in on for with by from as at into via using that this which while through across each per it its their be is are was were enabling ensuring improving reducing'.split())


def words(bullet):
    t = re.sub(r'\\[a-zA-Z]+', ' ', re.sub(r'^\\resumeItem\{', '', bullet)).lower()
    return {re.sub(r'(ing|ed|es|s)$', '', w) for w in re.findall(r'[a-z0-9+#]{3,}', t) if w not in STOP}


def variant_groups(lines):
    """[(project, [bullets])]: bullets of one project that look like versions of the same statement (shared wording, shown or not)."""
    out = []
    code = [untoggle(l) for l in lines]
    proj, bl = None, {}
    for c in code:
        if c.startswith('\\resumeProjectHeading'):
            proj = None
        elif c.startswith('{') and proj is None:
            proj = re.sub(r'\\[a-z]+|[{}$|\\]', ' ', c.split('}')[0])[:30].strip()
            bl[proj] = []
        elif c.startswith('\\resumeItem{') and proj:
            bl[proj].append(c)
    for pr, bs in bl.items():
        seen = set()
        for i, x in enumerate(bs):
            grp = [x]
            for j in range(i + 1, len(bs)):
                wx, wy = words(x), words(bs[j])
                if j not in seen and wx and wy and len(wx & wy) / min(len(wx), len(wy)) >= 0.45:
                    grp.append(bs[j]); seen.add(j)
            if len(grp) > 1 and i not in seen:
                out.append((pr, grp))
    return out


def shown_variants(tex):
    """Variant groups where more than one version is on the resume now."""
    lines = tex.splitlines()
    lines = lines[sections(lines)['Projects']:sections(lines)['Technical Skills']]
    out = []
    for pr, grp in variant_groups(lines):
        active = [g for g in grp if any(l.strip() == g or l.strip().startswith(g) for l in lines if not l.lstrip().startswith('%'))]
        if len(active) > 1:
            out.append((pr, active))
    return out


def verify(master, new):
    """List of problems with the edits (empty = only allowed changes)."""
    a, b = master.splitlines(), new.splitlines()
    sa, sb = sections(a), sections(b)
    need = ('Education', 'Experience', 'Projects', 'Technical Skills')
    if any(n not in sb for n in need):
        return ['a section heading is missing or commented out: ' + ', '.join(n for n in need if n not in sb)]
    if not b or '\\end{document}' not in new:
        return ['\\end{document} is missing']
    bad = []
    # the preamble and header, and everything from Education to Projects, differ only on the Coursework line (and the date)
    pre_a, pre_b = a[:sa['Projects']], b[:sb['Projects']]
    if len(pre_a) != len(pre_b):
        bad.append('lines were added or removed before the Projects section (only the Coursework line may change there, in place)')
    else:
        for n, (x, y) in enumerate(zip(pre_a, pre_b), 1):
            if x == y or (COURSEWORK.match(x) and COURSEWORK.match(y)):
                continue
            if rv.DATE_RX.sub('', x) == rv.DATE_RX.sub('', y):
                continue
            bad.append('line %d changed outside the allowed places (Coursework, Projects, Technical Skills): %s' % (n, y.strip()[:80]))
    # Coursework: only the owner's course names
    names = course_names()
    items = coursework_items(new)
    if not names:
        bad.append('applicant_profile.txt has no "Course names" section, so the Coursework line cannot be checked')
    elif not items:
        bad.append('the Coursework line is missing or not in the `\\resumeItem{\\textbf{Coursework:} ...}` shape')
    else:
        for it in items:
            if it.lower() not in names:
                bad.append('course "%s" is not one of the owner\'s course names (applicant_profile.txt, section Course names); use those names, never a transcript title' % it)
        if len({i.lower() for i in items}) != len(items):
            bad.append('a course is listed twice')
    # Projects: the same lines, each commented or uncommented, projects and bullets in any order
    bad += project_problems(a[sa['Projects']:sa['Technical Skills']], b[sb['Projects']:sb['Technical Skills']])
    # Technical Skills: only skills the master mentions somewhere
    known = ' '.join(a).lower()
    for item in skill_items(b[sb['Technical Skills']:]):
        if item.lower() not in known:
            bad.append('skill not in resume.tex: %s' % item)
    sl = skill_lines(b[sb['Technical Skills']:])
    if not sl:
        bad.append('Technical Skills has no skills left')
    for label, items in sl:
        if len(items) < 2:
            bad.append('skills line "%s" has %d skill; every line needs at least 2 (merge it into another line or drop it)' % (label, len(items)))
    if len({l.lower() for l, _ in sl}) != len(sl):
        bad.append('two skills lines share a label')
    return bad[:12]


def one_line_coursework(pdf):
    """True if the Coursework text is one line in the PDF (the next line is the Experience heading)."""
    t = subprocess.run(['pdftotext', '-layout', pdf, '-'], capture_output=True, text=True).stdout.splitlines()
    for i, l in enumerate(t):
        if 'Coursework:' in l:
            nxt = next((x.strip() for x in t[i + 1:] if x.strip()), '')
            return nxt.lower().startswith('experience')
    return False


def skills_one_line(pdf, labels):
    """Problems with the skills lines in the PDF: each label starts its own line and its text does not run onto a second line."""
    t = [x.strip() for x in subprocess.run(['pdftotext', '-layout', pdf, '-'], capture_output=True, text=True).stdout.splitlines() if x.strip()]
    bad = []
    for lab in labels:
        i = next((n for n, x in enumerate(t) if x.startswith(lab + ':')), None)
        if i is None:
            bad.append('"%s" does not start its own line (the previous line is missing its trailing \\\\)' % lab)
        elif i + 1 < len(t) and not any(t[i + 1].startswith(o + ':') for o in labels):
            bad.append('"%s" is longer than one line; shorten it or move skills into another line' % lab)
    return bad


def render(folder, date=None):
    """Compile folder/resume.tex (with the graduation date replaced when given) into <folder>/out/resume.pdf, or <folder>/YYYY-MM/resume.pdf with a date.
    Returns (pdf or None, report lines)."""
    name, exe = rv.engine()
    if not exe:
        return None, ['no LaTeX engine (tectonic, latexmk or pdflatex) on this machine']
    out = os.path.join(folder, 'out' if date is None else '%d-%02d' % date)  # the agent's resume.tex stays as written
    os.makedirs(out, exist_ok=True)
    tex = read(os.path.join(folder, 'resume.tex'))
    if date is not None:
        tex = rv.DATE_RX.sub(lambda m: m.group(1) + rv.fmt(date), tex, count=1)
    open(os.path.join(out, 'resume.tex'), 'w', encoding='utf-8').write(rv.for_engine(tex, name))
    pdf = os.path.join(out, 'resume.pdf')
    if os.path.exists(pdf):
        os.remove(pdf)
    r = rv.compile_tex(out, name, exe)
    if r.returncode != 0 or not os.path.exists(pdf):
        log = os.path.join(out, 'resume.log')
        tail = [l for l in (read(log).splitlines() if os.path.exists(log) else (r.stdout + r.stderr).splitlines()) if l.startswith('!') or 'rror' in l][:6]
        return None, ['COMPILE FAILED (%s exit %d): a broken LaTeX structure, usually an uncommented \\resumeItemListStart or \\resumeProjectHeading without its matching end line, or a stray brace'
                      % (name, r.returncode)] + tail
    chk = subprocess.run([sys.executable, config.script('check_resume.py'), pdf, '--min', '0'], capture_output=True, text=True)
    m = re.search(r'pages: (\d+)\s+fill: ([\d.]+)%', chk.stdout)
    pages, fill = (int(m.group(1)), float(m.group(2)) / 100) if m else (0, 0.0)
    rep = ['pages: %d   fill: %.1f%%' % (pages, fill * 100)]
    if chk.returncode != 0:
        rep.append('PAGE CHECK FAILED: ' + ' '.join(chk.stdout.split('FAIL:')[-1].split()) if 'FAIL:' in chk.stdout else chk.stdout + chk.stderr)
        return None, rep
    if not one_line_coursework(pdf):
        rep.append('COURSEWORK WRAPPED: the Coursework text takes more than one line in the PDF; shorten it')
        return None, rep
    sk = skills_one_line(pdf, [l for l, _ in skill_lines(read(os.path.join(out, 'resume.tex')).splitlines()[sections(read(os.path.join(out, 'resume.tex')).splitlines())['Technical Skills']:])])
    if sk:
        rep += ['SKILLS LINE: ' + x for x in sk]
        return None, rep
    free = (1.0 - fill) * 720
    rep.append('free space: about %.0fpt (one bullet line is about 12pt)' % free)
    if fill < TARGET_FILL:
        rep.append('UNDERFILLED: below %d%%; bring back a project, a bullet or a course if it fits' % round(TARGET_FILL * 100))
    return pdf, rep


def posting_text(url):
    """The posting's text for a listing URL (Jobright data, else the page text over curl), or a line starting NONE."""
    import screen_queue as sq  # noqa: E402
    jr, html = sq.fetch_jobright(url)
    if jr:
        out = ['TITLE: ' + (jr.get('jobTitle') or '')] + ['- ' + t[:500] for t in sq.texts_of(jr)]
        names = [str(x.get('name') if isinstance(x, dict) else x) for k in ('skillSummaries', 'skills', 'jobTechnologies') for x in (jr.get(k) or [])]
        names = [n for n in names if len(n) < 40]  # a long entry is a sentence, not a skill
        if names:
            out.append('SKILLS: ' + ', '.join(names)[:400])
        return '\n'.join(out)
    html = subprocess.run(['curl', '-sL', '-A', 'Mozilla/5.0', '-m', '40', url], capture_output=True, text=True).stdout
    html = re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>', ' ', html)
    text = re.sub(r'\s+', ' ', re.sub(r'(?s)<[^>]+>', ' ', html)).strip()
    return text[:6000] if len(text) > 400 else 'NONE: the page text could not be read over curl (a script-rendered page); work from the title and company, or tailor for general software engineering'


def cmd_posting(a):
    print(posting_text(a.url))


def cmd_transcript(a):
    t = subprocess.run(['pdftotext', '-raw', portfolio.TRANSCRIPT, '-'], capture_output=True, text=True).stdout
    if not t.strip():
        raise SystemExit('ERROR: transcript missing or unreadable: ' + portfolio.TRANSCRIPT)
    print(t)


def cmd_variants(a):
    lines = read(portfolio.RESUME_TEX).splitlines()
    lines = lines[sections(lines)['Projects']:sections(lines)['Technical Skills']]
    for pr, grp in variant_groups(lines):
        print('PROJECT %s: these bullets look like versions of the same statement; show ONE of them:' % pr)
        for g in grp:
            print('  -', re.sub(r'^\\resumeItem\{', '', g)[:150])


def cmd_courses(a):
    for label, codes in dict.fromkeys(course_names().values()):
        print('%s  [%s]' % (label, codes))


def cmd_start(a):
    f = folder_of(a.key)
    os.makedirs(f, exist_ok=True)
    for x in os.listdir(f):
        p = os.path.join(f, x)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    shutil.copyfile(portfolio.RESUME_TEX, os.path.join(f, 'resume.tex'))
    print(f)


def stamp(f):
    """What a go-ahead is tied to: the exact tailored text and the exact master it was checked against."""
    return hashlib.sha1((read(os.path.join(f, 'resume.tex')) + '\0' + read(portfolio.RESUME_TEX)).encode()).hexdigest()


def cmd_validate(a):
    """The gate: every rule, then the go-ahead file out/GO. The application only uses a tailored resume that has it."""
    f = os.path.abspath(a.folder)
    if os.path.dirname(f) != ROOT or not os.path.exists(os.path.join(f, 'resume.tex')):
        raise SystemExit('ERROR: %s is not a folder made by `start`' % f)
    go = os.path.join(f, 'out', 'GO')
    if os.path.exists(go):
        os.remove(go)
    bad = verify(read(portfolio.RESUME_TEX), read(os.path.join(f, 'resume.tex')))
    if bad:
        print('FAIL: edits outside what is allowed')
        for b in bad:
            print('  -', b)
        sys.exit(1)
    print('ok: only Coursework, Projects comments and Technical Skills changed; every skill is in resume.tex; every skills line has 2+ skills')
    pdf, rep = render(f)
    print('\n'.join(rep))
    if not pdf:
        print('FAIL')
        sys.exit(1)
    print('ok: compiles, one page, Coursework on one line, every skills line on one line')
    for pr, act in shown_variants(read(os.path.join(f, 'resume.tex'))):
        print('WARNING: two versions of the same statement are both shown in %s; show one (the longer when there is room): %s' % (pr, ' // '.join(x[12:60] for x in act)))
    open(go, 'w').write(stamp(f))
    print('PASS (go-ahead given)')


def cmd_pdf(a):
    d = portfolio.ym(a.date)
    f = folder_of(a.key)
    src = os.path.join(f, 'resume.tex')
    if not d or not os.path.exists(src) or not os.path.exists(os.path.join(f, 'out', 'resume.pdf')):
        print('NONE: no tailored resume for this listing')
        sys.exit(3)
    if verify(read(portfolio.RESUME_TEX), read(src)):  # resume.tex changed since, or the copy was edited by hand
        print('NONE: the tailored copy no longer matches the allowed edits of resume.tex')
        sys.exit(3)
    go = os.path.join(f, 'out', 'GO')
    if not os.path.exists(go) or read(go) != stamp(f):
        print('NONE: the tailored copy has no go-ahead (not validated, or edited or resume.tex changed since)')
        sys.exit(3)
    pdf, rep = render(f, d)
    if not pdf:
        print('NONE: ' + ' | '.join(rep))
        sys.exit(3)
    print(pdf)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('posting').add_argument('url')
    sub.add_parser('transcript'); sub.add_parser('courses'); sub.add_parser('variants')
    sub.add_parser('start').add_argument('key')
    sub.add_parser('validate').add_argument('folder')
    p = sub.add_parser('pdf'); p.add_argument('key'); p.add_argument('date')
    a = ap.parse_args()
    {'posting': cmd_posting, 'transcript': cmd_transcript, 'courses': cmd_courses, 'variants': cmd_variants, 'start': cmd_start, 'validate': cmd_validate, 'pdf': cmd_pdf}[a.cmd](a)


if __name__ == '__main__':
    main()
