#!/usr/bin/env python3
"""Graduation date per application, and the resume copy that shows it.

  resume_variant.py pick [--on-or-after "Mon YYYY"] [--on-or-before "Mon YYYY"]
        the graduation date to state for a posting: of the term ends in the owner's range (applicant_profile.txt,
        'Graduation range'), the one closest to the default that meets the limits given. Prints the date and the PDF
        to upload. Exit 1 if no date in the range meets them (a real graduation block).
  resume_variant.py pdf "Mon YYYY"       print the resume PDF that shows that date (built if a LaTeX engine exists)
  resume_variant.py build                build the copy for every date in the range
  resume_variant.py status               list each date in the range and whether its PDF is ready

A copy is resume.tex with ONLY the "Expected Graduation: <date>" text changed, written to
professional-portfolio/variants/<YYYY-MM>/resume.tex and compiled there to resume.pdf, then checked with
check_resume.py (one page, filled). A copy older than resume.tex is rebuilt. resume.tex itself is never changed.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import portfolio  # noqa: E402

VARIANTS = os.path.join(portfolio.DIR, 'variants')
TERM_END_MONTHS = (4, 8, 12)  # SFU terms end in April, August and December
DATE_RX = re.compile(r'(Expected Graduation:\s*)([A-Z][a-z]{2} \d{4})')


def fmt(d):
    return '%s %d' % (portfolio.MONTHS[d[1] - 1].capitalize(), d[0])


def terms():
    g = portfolio.graduation()
    if not g:
        raise SystemExit('ERROR: applicant_profile.txt has no "Expected graduation (default):" line')
    dflt, lo, hi = g
    out, y, m = [], lo[0], lo[1]
    while (y, m) <= hi:
        if m in TERM_END_MONTHS or (y, m) in (lo, hi, dflt):
            out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return dflt, out


def master_date():
    t = open(portfolio.RESUME_TEX, encoding='utf-8').read()
    hits = DATE_RX.findall(t)
    if len(hits) != 1:
        raise SystemExit('ERROR: resume.tex must hold exactly one "Expected Graduation: Mon YYYY" (found %d)' % len(hits))
    return portfolio.ym(hits[0][1])


def engine():
    for name in ('tectonic', 'latexmk', 'pdflatex'):
        p = shutil.which(name) or (os.path.expanduser('~/.local/bin/' + name) if os.path.exists(os.path.expanduser('~/.local/bin/' + name)) else None)
        if p:
            return name, p
    return None, None


def for_engine(tex, name):
    """tex ready for the engine: tectonic is XeTeX, where the pdfTeX-only unicode-mapping lines are not needed (XeTeX writes Unicode text itself)."""
    if name == 'tectonic':
        return re.sub(r'(?m)^(\s*)(\\input\{glyphtounicode\}|\\pdfgentounicode\s*=\s*1)', r'\1% \2  % pdfTeX only', tex)
    return tex


def compile_tex(folder, name, exe):
    """Compile folder/resume.tex to folder/resume.pdf; returns the CompletedProcess."""
    cmd = {'tectonic': [exe, '--keep-logs', 'resume.tex'], 'latexmk': [exe, '-pdf', '-interaction=nonstopmode', '-halt-on-error', 'resume.tex'],
           'pdflatex': [exe, '-interaction=nonstopmode', '-halt-on-error', 'resume.tex']}[name]
    return subprocess.run(cmd, cwd=folder, capture_output=True, text=True, timeout=300)


def fresh(pdf):
    return os.path.exists(pdf) and os.path.getmtime(pdf) >= os.path.getmtime(portfolio.RESUME_TEX)


def variant_pdf(d, build=True):
    """(path or None, note)."""
    if d == master_date() and fresh(portfolio.RESUME_PDF):
        return portfolio.RESUME_PDF, 'the master resume.pdf shows this date'
    folder = os.path.join(VARIANTS, '%d-%02d' % d)
    pdf = os.path.join(folder, 'resume.pdf')
    if fresh(pdf):
        return pdf, 'copy for %s' % fmt(d)
    if not build:
        return None, 'not built'
    name, exe = engine()
    if not exe:
        return None, 'no PDF for %s and no LaTeX engine on this machine (tectonic, latexmk or pdflatex); build it with `resume_variant.py build` where one exists' % fmt(d)
    os.makedirs(folder, exist_ok=True)
    tex = open(portfolio.RESUME_TEX, encoding='utf-8').read()
    new = DATE_RX.sub(lambda m: m.group(1) + fmt(d), tex, count=1)
    new = for_engine(new, name)
    changed = [b for a, b in zip(tex.splitlines(), new.splitlines()) if a != b]
    if len(tex.splitlines()) != len(new.splitlines()) or len([c for c in changed if 'pdfTeX only' not in c]) != (0 if d == master_date() else 1):
        raise SystemExit('ERROR: the copy differs from resume.tex in more than the date line; nothing built')
    open(os.path.join(folder, 'resume.tex'), 'w', encoding='utf-8').write(new)
    r = compile_tex(folder, name, exe)
    if r.returncode != 0 or not os.path.exists(pdf):
        return None, 'compiling the %s copy failed (%s exit %d); see %s' % (fmt(d), name, r.returncode, folder)
    chk = subprocess.run([sys.executable, config.script('check_resume.py'), pdf], capture_output=True, text=True)
    if chk.returncode != 0:
        os.remove(pdf)
        return None, 'the %s copy failed the one-page check: %s' % (fmt(d), (chk.stdout + chk.stderr).strip()[:200])
    return pdf, 'built the copy for %s' % fmt(d)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pick'); p.add_argument('--on-or-after'); p.add_argument('--on-or-before')
    p = sub.add_parser('pdf'); p.add_argument('date')
    sub.add_parser('build'); sub.add_parser('status')
    a = ap.parse_args()
    dflt, ts = terms()
    if a.cmd == 'pick':
        lo = portfolio.ym(a.on_or_after) if a.on_or_after else None
        hi = portfolio.ym(a.on_or_before) if a.on_or_before else None
        if (a.on_or_after and not lo) or (a.on_or_before and not hi):
            raise SystemExit('ERROR: give dates as "Mon YYYY", for example "May 2028"')
        ok = [t for t in ts if (not lo or t >= lo) and (not hi or t <= hi)]
        if not ok:
            print('NONE: no graduation date in the range %s to %s meets the posting (%s); this is a real graduation block'
                  % (fmt(ts[0]), fmt(ts[-1]), ', '.join(x for x in ('on or after ' + a.on_or_after if lo else '', 'on or before ' + a.on_or_before if hi else '') if x)))
            sys.exit(1)
        months = lambda t: abs((t[0] - dflt[0]) * 12 + t[1] - dflt[1])  # noqa: E731
        best = min(ok, key=lambda t: (months(t), t))
        pdf, note = variant_pdf(best)
        print('DATE: %s%s' % (fmt(best), ' (the default)' if best == dflt else ''))
        print('PDF: %s' % (pdf or 'NONE (%s)' % note))
        sys.exit(0 if pdf else 3)
    if a.cmd == 'pdf':
        d = portfolio.ym(a.date)
        if not d or d not in ts:
            raise SystemExit('ERROR: %r is not one of the dates in the range: %s' % (a.date, ', '.join(map(fmt, ts))))
        pdf, note = variant_pdf(d)
        print(pdf or 'NONE: ' + note)
        sys.exit(0 if pdf else 3)
    bad = 0
    for t in ts:
        pdf, note = variant_pdf(t, build=a.cmd == 'build')
        print('%-9s %s%s  %s' % (fmt(t), 'ready  ' if pdf else 'MISSING', ' (default)' if t == dflt else '', pdf or note))
        bad += not pdf
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
