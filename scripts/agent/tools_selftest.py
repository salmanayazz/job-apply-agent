#!/usr/bin/env python3
"""Self-test for tools.py: the command guard, output trimming, the restricted shell and image viewing."""
import os
import shutil
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import tools  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


for cmd in ('sudo rm x', 'echo hi; shutdown now', 'dd if=/dev/zero of=x', 'rm -rf /', 'cat secrets/jobs.env', 'cat scripts/secrets/x',
            'cat ~/job-apps/secrets/site_passwords.txt', 'cat .env', 'ls secrets', 'cat llm_keys.env', 'cat x/job_host.env'):
    check('refuses: ' + cmd, tools.guard(cmd), tools.guard(cmd))
for cmd in ('ls', 'cat .env.example', 'python3 scripts/resume/resume_variant.py pick', 'echo secretsauce', 'grep -r keys_secret x'):
    check('allows: ' + cmd, tools.guard(cmd) is None, tools.guard(cmd))
t = tools.trim('a' * 20000, 1000)
check('trim keeps head and tail', len(t) < 1100 and t.startswith('aaa') and t.endswith('aaa') and 'cut' in t)
check('trim leaves short text', tools.trim('short') == 'short')
if shutil.which('bash'):
    out = tools.shell('echo hello; echo oops >&2; exit 3')
    check('shell output and exit code', 'hello' in out and 'oops' in out and '[exit 3]' in out, out)
    check('shell timeout', 'timed out' in tools.run_shell('sleep 5', timeout=1))
    check('shell guard', 'refused' in tools.shell('cat secrets/jobs.env'))
    rs = tools.restricted_shell(r'echo\s', 'echo')
    check('restricted shell runs the allowed command', 'ok' in rs('echo ok'))
    check('restricted shell refuses others', 'refused' in rs('ls') and 'refused' in rs('echo ok; ls') and 'refused' in rs('echo $(ls)'))
else:
    print('SKIP shell tests: bash is not available')
d = tempfile.mkdtemp()
png = os.path.join(d, 'a.png')
open(png, 'wb').write(b'\x89PNG\r\n\x1a\n')
try:
    from pydantic_ai import BinaryContent, ToolReturn
    v = tools.view_image(png)
    check('view_image returns the image as extra content', isinstance(v, ToolReturn) and isinstance(v.return_value, str)
          and isinstance(v.content[0], BinaryContent) and v.content[0].media_type == 'image/png')
except ImportError:
    print('SKIP view_image: pydantic-ai is not installed')
check('view_image missing file', tools.view_image(os.path.join(d, 'none.png')).startswith('error'))
open(os.path.join(d, 'a.txt'), 'w').write('x')
check('view_image wrong type', tools.view_image(os.path.join(d, 'a.txt')).startswith('error'))
if not shutil.which('xdotool'):
    check('desktop tools say what is missing', 'xdotool' in tools.screen_key('Return'))
else:
    print('SKIP desktop tools: xdotool is installed, a real desktop would be driven')
check('tool sets', {r: len(tools.tools_for(r)) for r in tools.TOOLSETS} == {'screener': 1, 'tailor': 1, 'applicant': 6})
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
