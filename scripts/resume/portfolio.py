#!/usr/bin/env python3
"""Where the applicant's own files live, and the resume as plain text.

  portfolio.py            print the paths and whether each file exists
  portfolio.py --text     print resume.tex as plain text (what the scripts match on; commented-out lines dropped)

All of them are in professional-portfolio/ at the repo root (gitignored; JOB_APPS_PORTFOLIO in .env moves it):
  resume.tex                the resume source: the ONLY source of resume facts (dates, school, GPA, work history, skills)
  resume.pdf                the file uploaded to applications (compiled from resume.tex)
  applicant_profile.txt     facts the resume does not show (address, EEO, work authorization, owner decisions)
  SFU_TSCRPT_U.pdf          unofficial transcript, only for a required transcript slot
JOB_APPS_PORTFOLIO overrides the folder (selftests).
"""
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)

DIR = os.environ.get('JOB_APPS_PORTFOLIO') or config.PORTFOLIO
RESUME_TEX = os.path.join(DIR, 'resume.tex')
RESUME_PDF = os.path.join(DIR, 'resume.pdf')
PROFILE = os.path.join(DIR, 'applicant_profile.txt')
TRANSCRIPT = os.path.join(DIR, 'SFU_TSCRPT_U.pdf')

# Documents besides the resume that can go into an upload slot: name -> (file, words that name it in a form label).
DOCUMENTS = {'transcript': (TRANSCRIPT, ('transcript', 'academic record', 'grade report'))}


def documents():
    """{name: path} of the DOCUMENTS whose file exists."""
    return {name: path for name, (path, _) in DOCUMENTS.items() if os.path.isfile(path)}


def document_for(label):
    """The name of the document a form label asks for (a DOCUMENTS entry), or ''."""
    label = (label or '').lower()
    return next((name for name, (_, words) in DOCUMENTS.items() if any(w in label for w in words)), '')


def tex_to_text(tex):
    """LaTeX source to readable text: comments dropped (a line commented out is not on the resume), commands removed,
    their brace arguments kept."""
    out = []
    for line in tex.splitlines():
        line = re.sub(r'(?<!\\)%.*', '', line)  # comment to end of line (\% is a literal percent sign)
        if line.strip():
            out.append(line)
    t = '\n'.join(out)
    if '\\begin{document}' in t:  # the preamble (packages, macro definitions) is not resume text
        t = t.split('\\begin{document}', 1)[1]
    t = t.replace('\\end{document}', '')
    t = re.sub(r'\\href\{[^{}]*\}', '', t)  # keep the link text, drop the target
    t = re.sub(r'\\(begin|end)\{[^{}]*\}(\[[^\]]*\])?', ' ', t)  # environment names and options are layout
    t = re.sub(r'\\(vspace|hspace|vskip|hskip)\*?\{[^{}]*\}', ' ', t)
    t = t.replace('\\\\', '\n').replace('\\%', '%').replace('\\&', '&').replace('\\$', '$').replace('\\_', '_').replace('\\#', '#').replace('~', ' ')
    t = re.sub(r'\\[A-Za-z]+\*?(\[[^\]]*\])?', ' ', t)  # remaining commands; their {arguments} stay
    t = re.sub(r'\$[^$]*\$', ' ', t)  # math such as $|$ separators
    t = t.replace('{', ' ').replace('}', ' ')
    t = re.sub(r'[ \t]+', ' ', t)
    return '\n'.join(l.strip() for l in t.splitlines() if l.strip())


def resume_text():
    """resume.tex as plain text, or None if it is missing."""
    try:
        return tex_to_text(open(RESUME_TEX, encoding='utf-8', errors='replace').read())
    except FileNotFoundError:
        return None


MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']


def ym(text):
    """'Apr 2028' -> (2028, 4), or None."""
    m = re.match(r'\s*([A-Za-z]{3})[a-z]*\.?\s+(\d{4})', text or '')
    return (int(m.group(2)), MONTHS.index(m.group(1).lower()) + 1) if m and m.group(1).lower() in MONTHS else None


def graduation():
    """(default, earliest, latest) graduation as (year, month) from applicant_profile.txt, or None if not given."""
    try:
        t = open(PROFILE, encoding='utf-8', errors='replace').read()
    except FileNotFoundError:
        return None
    d = re.search(r'^Expected graduation \(default\):\s*(.+)$', t, re.M | re.I)
    r = re.search(r'^Graduation range:\s*([A-Za-z]{3}[a-z]*\.? \d{4})\s+to\s+([A-Za-z]{3}[a-z]*\.? \d{4})', t, re.M | re.I)
    if not d or not ym(d.group(1)):
        return None
    dflt = ym(d.group(1))
    lo, hi = (ym(r.group(1)), ym(r.group(2))) if r else (dflt, dflt)
    return dflt, lo or dflt, hi or dflt


def main():
    if '--text' in sys.argv:
        t = resume_text()
        if t is None:
            print('ERROR: %s not found' % RESUME_TEX)
            sys.exit(1)
        print(t)
        return
    for p in (RESUME_TEX, RESUME_PDF, PROFILE, TRANSCRIPT):
        print('%s  %s' % ('ok     ' if os.path.exists(p) else 'MISSING', p))


if __name__ == '__main__':
    main()
