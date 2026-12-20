#!/usr/bin/env python3
"""Self-test for tools.py: the command guard, output trimming, the restricted shell and image viewing."""
import os
import shutil
import sys
import tempfile
os.environ['JOB_APPS_SCRATCH'] = tempfile.mkdtemp(prefix='tools_scratch_')  # saved long outputs go here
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
check('trim keeps head and tail', len(t) < 1400 and t.startswith('aaa') and t.endswith('aaa') and 'cut' in t)
check('trim says where the full output is and how much was cut', 'full output in ' in t and '[19000 of 20000 characters cut; ' in t, t[:300])
_path = t.split('full output in ')[1].split(']')[0]
check('the full output is in that file, in the scratch folder', os.path.exists(_path) and len(open(_path, encoding='utf-8').read()) == 20000
      and os.path.dirname(_path) == config.SCRATCH, _path)
t1, t2 = tools.trim('x' * 5000, 100, 'stdout'), tools.trim('y' * 5000, 100, 'stderr')
check('two outputs cut at once get different files, each named for its stream', 'full stdout in ' in t1 and 'full stderr in ' in t2
      and t1.split('full stdout in ')[1].split(']')[0] != t2.split('full stderr in ')[1].split(']')[0])
check('without save the cut note has no file', tools.trim('z' * 5000, 100, save=False).split('\n')[1] == '... [4900 of 5000 characters cut] ...')
for _ in range(8):
    tools.scratch_file('keep_', '.txt', keep=3)
check('scratch_file keeps only the newest few files of its prefix', len([f for f in os.listdir(config.SCRATCH) if f.startswith('keep_')]) == 3)
check('the output limit follows the window, at most 40000 characters', tools.output_limit(None) == 40000 and tools.output_limit(200000) == 40000
      and tools.output_limit(50000) == 20000 and tools.output_limit(20000) == 8000 and tools.output_limit(1000) == 2000)
check('shell output up to 40000 characters is not cut', len(tools.trim('b' * 39000)) == 39000)
check('trim leaves short text', tools.trim('short') == 'short')
if shutil.which('bash'):
    out = tools.shell('echo hello; echo oops >&2; exit 3')
    check('shell output and exit code', 'hello' in out and 'oops' in out and '[exit 3]' in out, out)
    check('shell timeout', 'timed out' in tools.run_shell('sleep 5', timeout=1))
    check('shell guard', 'refused' in tools.shell('cat secrets/jobs.env'))
    check('run(): argv without a shell, stdout, stderr and code', tools.run([sys.executable, '-c', 'import sys; print("hi"); sys.stderr.write("w"); sys.exit(3)']) == ('hi\n', 'w', 3))
    check('run(): a missing program is a clear error, not a raise', tools.run(['no-such-program-xyz'])[2] is None)
    check('run(): a timeout gives no exit code', tools.run([sys.executable, '-c', 'import time; time.sleep(5)'], timeout=1)[2] is None)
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
check('tool sets', {r: len(tools.tools_for(r)) for r in tools.TOOLSETS} == {'screener': 1, 'tailor': 1, 'applicant': 8, 'answerer': 0})
check('only the applicant has the page tools', {'decide_answers', 'check_answers'} <= {t.__name__ for t in tools.tools_for('applicant')}
      and not {t.__name__ for t in tools.tools_for('answerer')})
ACT, DOM = config.script('cdp_act.py'), config.script('cdp_dom.py')
BROWSER = {'cdp_act.py': None, 'cdp_dom.py': None}
rel = lambda p: os.path.relpath(p, config.REPO).replace(os.sep, '/')  # noqa: E731
for cmd in ('python3 %s click --ref e1' % rel(ACT), 'python3 "%s" dropdown --ref e2 --value "A|B"' % ACT, 'python3 %s --json --answers' % rel(DOM),
            'python %s type --ref e1 --value "a;b $(ls) `x` > f"' % rel(ACT)):
    argv, why = tools.restricted_argv(cmd, BROWSER)
    check('browser shell allows: ' + cmd, argv and why is None, why)
argv, _ = tools.restricted_argv('python3 "%s" dropdown --ref e2 --value "A|B"' % ACT, BROWSER)
check('quotes keep one argument together and the script is its real path', argv[2:] == ['dropdown', '--ref', 'e2', '--value', 'A|B'] and os.path.realpath(argv[1]) == os.path.realpath(ACT), argv)
argv, why = tools.restricted_argv('python3 %s upload --ref e1 --file secr?ts/x.env' % rel(ACT), BROWSER)
check('a glob is never expanded: there is no shell, the text goes to the script as it is', argv and argv[-1] == 'secr?ts/x.env', (argv, why))
bypass = {
    'an interpreter option that ends in the script name': "python3 '-cimport os#cdp_act.py'",
    'an interpreter option before the script': 'python3 -c "print(1)" %s' % rel(ACT),
    'another interpreter': 'bash %s click' % rel(ACT),
    'another script': 'python3 scripts/tracking/record.py write APPLIED',
    'a script of that name elsewhere': 'python3 /tmp/cdp_act.py click',
    'a bare name that is not the script': 'python3 cdp_act.py click',
    '; chaining': 'python3 %s click --ref e1; ls' % rel(ACT),
    '&& chaining': 'python3 %s click --ref e1 && ls' % rel(ACT),
    'a pipe': 'python3 %s click --ref e1 | cat' % rel(ACT),
    'a redirect': 'python3 %s click --ref e1 > f' % rel(ACT),
    'command substitution': 'python3 %s type --value $(ls)' % rel(ACT),
    'an unclosed quote': 'python3 %s type --value "a' % rel(ACT),
    'the secrets folder': 'python3 %s upload --file secrets/jobs.env' % rel(ACT),
    'the secrets folder by a dotted path': 'python3 %s upload --file a/../secrets/jobs.env' % rel(ACT),
    'the secrets folder after =': 'python3 %s upload --file=%s/jobs.env' % (rel(ACT), config.SECRETS_DIR),
    'a key file': 'python3 %s upload --file ~/x/llm_keys.env' % rel(ACT),
    'the home folder form of the secrets folder': 'python3 %s upload --file ~/job-apps/secrets/site_passwords.txt' % rel(ACT),
}
for what, cmd in bypass.items():
    argv, why = tools.restricted_argv(cmd, BROWSER)
    check('browser shell refuses ' + what, argv is None and why, (cmd, argv, why))
check('the screener shell takes only pick', tools.restricted_argv('python3 scripts/resume/resume_variant.py pick --on-or-after "May 2028"', {'resume_variant.py': ('pick',)})[0]
      and tools.restricted_argv('python3 scripts/resume/resume_variant.py write', {'resume_variant.py': ('pick',)})[0] is None
      and tools.restricted_argv('python3 scripts/resume/resume_variant.py', {'resume_variant.py': ('pick',)})[0] is None)
if shutil.which('bash'):
    _before = len(os.listdir(config.SCRATCH))
    check('the shell saves a long output and says where', 'full stdout in ' in tools.run_shell('head -c 3000 /dev/zero | tr "\\0" a', limit=100))
    check('the restricted shell and the page runner write no file', 'full' not in tools.format_run(*tools.run(['bash', '-c', 'head -c 3000 /dev/zero | tr "\\0" a'], limit=100, save=False), save=False)
          and len(os.listdir(config.SCRATCH)) == _before + 1)
    rs = tools.restricted_shell(BROWSER, 'x')
    check('the restricted shell refuses a bad command without running anything', 'refused' in rs('ls; cat /etc/passwd') and 'refused' in rs('python3 -c "print(1)"'))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
