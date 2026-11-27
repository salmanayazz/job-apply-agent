import sys
p = '/home/hermes/job-apps/professional-portfolio/tailored/6b04716621f0a1e0c849b0ce-99b217c4/resume.tex'
text = open(p, encoding='utf-8', newline='').read()
nl = '\r\n' if '\r\n' in text else '\n'
L = text.split(nl)

def ind(s):
    return s[:len(s) - len(s.lstrip())]

# 1. Coursework line
for i, l in enumerate(L):
    if r'\textbf{Coursework:}' in l:
        L[i] = ind(l) + r'\resumeItem{\textbf{Coursework:} Distributed Systems, Databases, Software Engineering, Web Development, Data Structures and Algorithms} % Backend Development, Software Engineering'
        break
else:
    sys.exit('no coursework')

# 2. Comment out Nudge block
a = next(i for i, l in enumerate(L) if l.strip() == r'\resumeProjectHeading' and 'Nudge' in L[i+1])
e = next(j for j in range(a, len(L)) if r'\resumeItemListEnd' in L[j])
for j in range(a, e+1):
    if not L[j].lstrip().startswith('%'):
        L[j] = '  % ' + L[j].lstrip()

# 3. Uncomment Recipe App block, hide weak bullets
a = next(i for i, l in enumerate(L) if l.strip() == '% ' + r'\resumeProjectHeading' and 'Recipe App' in L[i+1])
e = next(j for j in range(a, len(L)) if r'\resumeItemListEnd' in L[j])
keep = ['Developed a full-stack recipe', 'Utilized Node.js', 'Automated testing and deployment']
for j in range(a, e+1):
    s = L[j].lstrip()
    if s.startswith('%'):
        s = s[1:].lstrip(' ')
    if r'\resumeItem{' in s:
        if any(k in s for k in keep):
            L[j] = '    ' + s
        else:
            L[j] = '    % ' + s
    else:
        L[j] = '    ' + s

# 4. Skills lines
repl = [
  (r'\textbf{Languages}{: JavaScript, TypeScript, Python, Go, Java, HTML, CSS, Sass, C, C++, SQL}', r'\textbf{Languages}{: TypeScript, JavaScript, Python, Go, Java, SQL, C++, HTML, CSS}'),
  (r'\textbf{Libraries and Frameworks}{: FastAPI, Gin, Express, Spring Boot, React, Node.js, Next.js}', r'\textbf{Libraries and Frameworks}{: React, Next.js, Node.js, Express, FastAPI, Gin, Spring Boot}'),
  (r'\textbf{Tools}{: Amazon Web Services (AWS), Docker, Git, Github Actions, Linux, Kubernetes, Claude Code}', r'\textbf{Tools}{: Docker, Kubernetes, Amazon Web Services (AWS), Git, Github Actions, Linux, Claude Code}'),
  (r'\textbf{Databases}{: MongoDB, PostgreSQL, MS SQL Server, SQLite, Redis}', r'\textbf{Databases}{: PostgreSQL, MongoDB, Redis, MS SQL Server, SQLite}'),
]
for old, new in repl:
    hits = [i for i, l in enumerate(L) if old in l]
    if len(hits) != 1:
        sys.exit('skill match failed: ' + old)
    L[hits[0]] = L[hits[0]].replace(old, new)

open(p, 'w', encoding='utf-8', newline='').write(nl.join(L))
print('edited OK')
