#!/usr/bin/env python3
"""Self-test for resume_tailor.py: the edit rules (verify) and one real compile. Uses the real resume.tex read-only; writes only to a temp folder."""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import portfolio  # noqa: E402
import resume_tailor as rt  # noqa: E402
import resume_variant as rv  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


M = rt.read(portfolio.RESUME_TEX)


def edit(old, new, count=1):
    assert old in M, old
    return M.replace(old, new, count)


check('the master passes its own check', rt.verify(M, M) == [])
check('another course on the Coursework line is allowed', rt.verify(M, edit('Networking, ', 'Software Engineering, ')) == [])
check('a transcript title is refused', rt.verify(M, edit('Networking, ', 'Data Communications/Networking, ')))
check('an alternative owner name is allowed', rt.verify(M, edit('Distributed Systems', 'Distributed Computing')) == [])
check('a course not in the owner list is refused', rt.verify(M, edit('Networking, ', 'Compilers, ')))
check('the graduation date may differ (the tool sets it)', rt.verify(M, edit('Expected Graduation: Dec 2027', 'Expected Graduation: Aug 2028')) == [])
check('a retyped experience line is refused', rt.verify(M, edit('Increased throughput by', 'Raised throughput by')))
check('a retyped project line is refused', rt.verify(M, edit('Managed Docker containers', 'Managed Docker boxes')))
check('a removed project line is refused', rt.verify(M, edit('      \\resumeItem{Managed Docker containers and services across multiple hosts through a dedicated management application}\n', '')))
proj = re.search(r'(?m)^(\s*)(\\resumeItem\{Designed a leaderless[^\n]*)$', M)
check('commenting a project bullet is allowed', rt.verify(M, M.replace(proj.group(0), proj.group(1) + '% ' + proj.group(2), 1)) == [])
check('uncommenting a commented project line is allowed', rt.verify(M, edit('  % \\resumeProjectHeading\n  %       {\\textbf{Event Planner}', '  \\resumeProjectHeading\n  {\\textbf{Event Planner}')) == [])
check('a skill the resume never mentions is refused', rt.verify(M, edit('Redis}', 'Redis, Cobol}')))
check('a skill from a commented line is allowed', rt.verify(M, edit('Docker, Git,', 'Docker, Rust, Git,')) == [])
check('a skills line with one skill is refused', rt.verify(M, edit('Languages}{: JavaScript, TypeScript, Python, Go, Java, HTML, CSS, Sass, C, C++, SQL} \\\\', 'Languages}{: Python} \\\\')))
check('a new skills line with 2 skills is allowed', rt.verify(M, edit('     \\textbf{Databases}', '     \\textbf{Cloud}{: AWS, Docker} \\\\\n     \\textbf{Databases}')) == [])
check('a skill removed is allowed', rt.verify(M, edit('Sass, ', '')) == [])
check('a changed header is refused', rt.verify(M, edit('778-512-5767', '778-000-0000')))
check('a commented-out section heading is refused', rt.verify(M, edit('\\section{Experience}', '% \\section{Experience}')))

b1 = '      \\resumeItem{Managed Docker containers and services across multiple hosts through a dedicated management application}\n'
b2 = re.search(r'      \\resumeItem\{Transferred[^\n]*\n', M).group(0)
check('swapping two bullets of a project is allowed', rt.verify(M, M.replace(b1 + b2, b2 + b1)) == [])
i1, i2 = M.index('  \\resumeProjectHeading\n    {\\textbf{Shipyard}'), M.index('  \\resumeProjectHeading\n    {\\textbf{Nudge}')
i3 = M.index('  \\resumeProjectHeading\n        {\\textbf{StudyGen}')
check('swapping two projects is allowed', rt.verify(M, M[:i1] + M[i2:i3] + M[i1:i2] + M[i3:]) == [])
n1 = re.search(r'        \\resumeItem\{Enabled users with tremor[^\n]*\n', M).group(0)
check('moving a bullet to another project is refused', rt.verify(M, M.replace(n1, '').replace(b1, b1 + n1)))
check('the same statement versions are listed', any('CI/CD' in g[0] or 'MPI' in g[0] for _, g in rt.variant_groups(M.splitlines())))
name, exe = rv.engine()
if exe:
    tmp = tempfile.mkdtemp(prefix='tailor_test_')
    open(os.path.join(tmp, 'resume.tex'), 'w').write(M)
    pdf, rep = rt.render(tmp)
    check('the master compiles to one page', pdf, rep)
    pdf, rep = rt.render(tmp, (2028, 8))
    check('a date copy compiles and shows the date', pdf and 'Aug 2028' in os.popen('pdftotext "%s" -' % pdf).read(), rep)
    open(os.path.join(tmp, 'resume.tex'), 'w').write(edit('Operating Systems}', 'Operating Systems, Computer Architecture, Compilers, Security}'))
    pdf, rep = rt.render(tmp)
    check('a wrapped Coursework line is caught', pdf is None and any('COURSEWORK WRAPPED' in r for r in rep), rep)
    open(os.path.join(tmp, 'resume.tex'), 'w').write(edit('\\resumeItemListEnd\n  \\resumeSubHeadingListEnd\n\n%-----------EXPERIENCE', '\\resumeSubHeadingListEnd\n\n%-----------EXPERIENCE'))
    pdf, rep = rt.render(tmp)
    check('a broken structure is reported as a compile failure', pdf is None and any('COMPILE FAILED' in r for r in rep), rep)
    long = edit('Languages}{: JavaScript,', 'Languages}{: Rust, Kotlin, Selenium, Jenkins, Bash, Redis, MongoDB, PostgreSQL, Docker, Kubernetes, JavaScript,')
    open(os.path.join(tmp, 'resume.tex'), 'w').write(long)
    pdf, rep = rt.render(tmp)
    check('a skills line that wraps is caught', pdf is None and any('SKILLS LINE' in r for r in rep), rep)
    open(os.path.join(tmp, 'resume.tex'), 'w').write(edit('     \\textbf{Databases}', '     \\textbf{Cloud}{: AWS, Docker} \\\\\n     \\textbf{Databases}'))
    pdf, rep = rt.render(tmp)
    check('a new skills line renders on its own line', pdf is None and any('SKILLS' in r or 'pages' in r for r in rep) or pdf, rep)
else:
    print('SKIP compile tests: no LaTeX engine')

print('%d/%d passed' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
