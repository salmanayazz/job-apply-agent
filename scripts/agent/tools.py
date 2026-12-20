#!/usr/bin/env python3
"""The tools the pipeline's agents can call. Plain functions: Pydantic AI reads each docstring as the tool's description.

  shell(cmd, timeout)        run a shell command in the repo (guarded, output trimmed)
  view_image(path)           look at a PNG or JPEG file
  screen_shot()              screenshot of the VNC desktop
  screen_click(x, y)         click at desktop pixel x, y
  screen_key(keys)           press a key or combination (xdotool names, e.g. Return, ctrl+a)
  screen_type(text)          type text where the focus is
  decide_answers(...)        (applicant only, fill_page.py) has the answerer agent decide the answers on a form page
  check_answers()            (applicant only, fill_page.py) checks in code that the page shows them

The desktop tools need xdotool and ImageMagick (`import`) and act on config.DISPLAY. Per-role sets are in TOOLSETS.
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()

MAX_OUT = 40000  # most characters of a command's output shown (the start and the end); output_limit() lowers it for small windows
MAX_IMAGE = 8 * 1024 * 1024
# Commands that must never run, and anything that names the secrets folder or the files that hold keys.
BLACKLIST = ('sudo', 'mkfs', 'shutdown', 'reboot', 'poweroff', 'dd if=', 'rm -rf /')
SECRET_RX = re.compile(r'(^|[\s/\\\'"=:~])(scripts[/\\])?secrets([/\\\s\'"]|$)|job_host\.env|llm_keys\.env|(^|[\s/\\\'"=])\.env(\s|$|[\'"])', re.I)


def guard(cmd):
    """None when the command may run, else the reason it is refused."""
    low = (cmd or '').lower()
    for b in BLACKLIST:
        if b in low:
            return 'refused: the command contains %r' % b
    if SECRET_RX.search(cmd or ''):
        return 'refused: the secrets folder and key files are off limits'
    return None


def scratch_file(prefix, suffix='', keep=50):
    """A new, uniquely named empty file in the scratch folder (config.SCRATCH); the oldest files with the same prefix
    are deleted so that at most `keep` remain. Returns its path ('' if it cannot be made)."""
    try:
        os.makedirs(config.SCRATCH, exist_ok=True)
        old = sorted((os.path.join(config.SCRATCH, f) for f in os.listdir(config.SCRATCH) if f.startswith(prefix)), key=os.path.getmtime)
        for f in old[:max(0, len(old) - keep + 1)]:
            try:
                os.remove(f)
            except OSError:
                pass
        fd, path = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=config.SCRATCH)
        os.close(fd)
        return path
    except OSError:
        return ''


def save_full(text):
    """Save text to a new scratch file; its path ('' if it cannot be written)."""
    path = scratch_file('out_', '.txt')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path
    except OSError:
        return ''


def output_limit(window=None):
    """The most characters of one command's output to show: a tenth of the model's context window (about four
    characters a token), at most MAX_OUT. No window given: MAX_OUT."""
    return MAX_OUT if not window else max(2000, min(MAX_OUT, int(window * 4 * 0.1)))


def trim(text, limit=MAX_OUT, label='output', save=True):
    """text, or its start and end when longer than limit, saying how much was cut and, with save, where the full text
    is saved (label names what it is: stdout or stderr)."""
    if len(text) <= limit:
        return text
    h = limit // 2
    path = save_full(text) if save else ''
    where = '; full %s in %s' % (label, path) if path else ''
    return '%s\n... [%d of %d characters cut%s] ...\n%s' % (text[:h], len(text) - limit, len(text), where, text[-h:])


def run(cmd, timeout=120, limit=MAX_OUT, save=True):
    """Run cmd (a string for bash, or an argv list run without a shell) in the repo.
    Returns (stdout, stderr, exit code); the code is None and stderr says why when it timed out or could not start.
    save: keep the full text of an output that is cut in a scratch file."""
    timeout = max(1, min(int(timeout or 120), 900))
    argv = ['bash', '-c', cmd] if isinstance(cmd, str) else list(cmd)
    try:
        p = subprocess.run(argv, cwd=config.REPO, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, DISPLAY=config.DISPLAY), errors='replace')
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ''
        return trim(out if isinstance(out, str) else out.decode(errors='replace'), limit, 'stdout', save), 'timed out after %ds' % timeout, None
    except OSError as e:
        return '', 'cannot run %s: %s' % (argv[0], e), None
    return trim(p.stdout or '', limit, 'stdout', save), (p.stderr or '').strip(), p.returncode


def format_run(out, err, code, limit=MAX_OUT, save=True):
    """The text a shell tool returns: stdout (already trimmed by run), then stderr and the exit code."""
    if code is None:
        return (out + '\n' if out else '') + '[%s]' % err
    return out + (('\n[stderr]\n' + trim(err, limit, 'stderr', save)) if err else '') + '\n[exit %d]' % code


def run_shell(cmd, timeout=120, limit=MAX_OUT):
    """Run cmd with bash in the repo; returns the output and the exit code as text. limit: characters kept."""
    why = guard(cmd)
    return why or format_run(*run(cmd, timeout, limit), limit)


# Characters that chain or redirect commands; a token made only of them (outside quotes) is refused.
SHELL_PUNCT = '();<>|&'


def is_python(arg0):
    """True for python, python3 or the python of this venv."""
    if arg0 in ('python', 'python3'):
        return True
    p = os.path.realpath(os.path.expanduser(arg0))
    return p in {os.path.realpath(x) for x in (sys.executable, *(os.path.join(config.VENV, 'bin', n) for n in ('python', 'python3')))}


def in_secrets(arg):
    """True when an argument names the secrets folder or a key file: by its text, or by the path it resolves to."""
    for part in {arg, arg.split('=', 1)[-1]}:
        if SECRET_RX.search(part):
            return True
        try:
            path = os.path.realpath(os.path.join(config.REPO, os.path.expanduser(part)))
        except (ValueError, OSError):  # text that is no path at all
            continue
        secrets = os.path.realpath(config.SECRETS_DIR)
        if path == secrets or path.startswith(secrets + os.sep):
            return True
    return False


def restricted_argv(cmd, scripts):
    """(argv, None) when cmd is `python <script> args` for one of the scripts, else (None, reason). scripts maps a script
    file name to the first arguments it may be given (None: anything). The command is split like a shell would but is
    never run by one, so quoting, globs, `;`, `$()` and the like are plain text."""
    why = guard(cmd)
    if why:
        return None, why
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=SHELL_PUNCT)
        lex.whitespace_split = True
        argv = list(lex)
    except ValueError as e:
        return None, 'refused: cannot read the command (%s)' % e
    if any(set(a) <= set(SHELL_PUNCT) for a in argv):
        return None, 'refused: no pipes, redirects, `;`, `&` or substitution: one command only'
    if len(argv) < 2 or not is_python(argv[0]) or argv[1].startswith('-'):
        return None, 'refused: only `python <script> ...` is allowed'
    target = os.path.realpath(os.path.join(config.REPO, os.path.expanduser(argv[1])))
    name = next((n for n in scripts if target == os.path.realpath(config.script(n))), None)
    if not name:
        return None, 'refused: only %s may be run' % ', '.join(scripts)
    if scripts[name] is not None and (len(argv) < 3 or argv[2] not in scripts[name]):
        return None, 'refused: %s only takes %s as its first argument' % (name, '/'.join(scripts[name]))
    if any(in_secrets(a) for a in argv[1:]):
        return None, 'refused: the secrets folder and key files are off limits'
    return [argv[0], target] + [os.path.expanduser(a) if a.startswith('~') else a for a in argv[2:]], None


def shell_tool(limit=MAX_OUT):
    """The shell tool, showing at most `limit` characters of a command's output."""
    def shell(cmd: str, timeout: int = 120) -> str:
        """Run a shell command (bash, in the job-apps folder) and return its output and exit code. Each call is a fresh
        shell, so set variables and `cd` inside the same command. timeout is in seconds (default 120, at most 900).
        A long output is cut in the middle and the full text is saved to the file named in the cut note; read part of
        it with `sed -n 'START,ENDp' FILE` or `tail -c`."""
        return run_shell(cmd, timeout, limit)
    return shell


shell = shell_tool()


def restricted_shell(scripts, what):
    """A shell tool that only runs `python <script> ...` for the scripts (see restricted_argv); `what` says which in words."""
    def shell(cmd: str, timeout: int = 60) -> str:
        argv, why = restricted_argv(cmd, scripts)
        return why or format_run(*run(argv, timeout, save=False), save=False)
    shell.__doc__ = 'Run a shell command and return its output and exit code. Only %s is allowed.' % what
    return shell


def image_result(data, media_type, note):
    """Return an image to the model. It goes in a separate user message, not in the tool result, because some
    providers reject images inside tool results."""
    from pydantic_ai import BinaryContent, ToolReturn
    return ToolReturn(return_value=note, content=[BinaryContent(data=data, media_type=media_type)])


def view_image(path: str):
    """Look at an image file (PNG or JPEG), for example a screenshot saved by cdp_act.py shot."""
    why = guard(path)
    if why:
        return why
    p = os.path.expanduser(path)
    if not os.path.isfile(p):
        return 'error: no such file: %s' % path
    if os.path.getsize(p) > MAX_IMAGE:
        return 'error: the image is larger than %d MB' % (MAX_IMAGE // 1048576)
    ext = os.path.splitext(p)[1].lower()
    if ext not in ('.png', '.jpg', '.jpeg'):
        return 'error: only PNG and JPEG files can be viewed'
    with open(p, 'rb') as f:
        return image_result(f.read(), 'image/png' if ext == '.png' else 'image/jpeg', 'image attached: %s' % os.path.basename(p))


def _xdo(*args):
    exe = shutil.which('xdotool')
    if not exe:
        return 'error: xdotool is not installed (sudo apt install xdotool)'
    p = subprocess.run([exe] + [str(a) for a in args], capture_output=True, text=True, timeout=30,
                       env=dict(os.environ, DISPLAY=config.DISPLAY))
    return 'ok' if p.returncode == 0 else 'error: ' + (p.stderr or p.stdout).strip()[-200:]


def screen_shot():
    """Screenshot of the whole VNC desktop (the browser and any dialog over it)."""
    exe = shutil.which('import')
    if not exe:
        return 'error: ImageMagick is not installed (sudo apt install imagemagick)'
    out = scratch_file('screen_', '.png', keep=10)
    if not out:
        return 'error: cannot write the screenshot file in ' + config.SCRATCH
    p = subprocess.run([exe, '-window', 'root', out], capture_output=True, text=True, timeout=30,
                       env=dict(os.environ, DISPLAY=config.DISPLAY))
    if p.returncode or not os.path.getsize(out):
        return 'error: screenshot failed: ' + p.stderr.strip()[-200:]
    try:
        with open(out, 'rb') as f:
            return image_result(f.read(), 'image/png', 'screenshot attached')
    finally:
        os.remove(out)


def screen_click(x: int, y: int) -> str:
    """Left-click at pixel x, y of the desktop screenshot."""
    return _xdo('mousemove', int(x), int(y), 'click', 1)


def screen_key(keys: str) -> str:
    """Press a key or combination, in xdotool names: Return, Escape, Tab, ctrl+a, alt+Left."""
    return _xdo('key', keys)


def screen_type(text: str) -> str:
    """Type text at the current focus (use screen_click first to focus a field)."""
    return _xdo('type', '--delay', 30, '--', text)


SCREEN = (screen_shot, screen_click, screen_key, screen_type)


def applicant_tools(window=None):
    import fill_page  # (fill_page imports this module, so it is imported here)
    return [shell_tool(output_limit(window)), view_image, *SCREEN, fill_page.decide_answers, fill_page.check_answers]


# Each role's tools, as a function of the model's context window (sizes the shell's output limit).
TOOLSETS = {
    'screener': lambda window=None: [restricted_shell({'resume_variant.py': ('pick',)}, 'resume_variant.py pick')],
    'tailor': lambda window=None: [shell_tool(output_limit(window))],
    'applicant': applicant_tools,
    'answerer': lambda window=None: [],  # decides answers from the text it is given; it has no browser
}
# Tools whose newest result the history keeps in full, per role (a plan that later steps act on).
KEEP_LATEST = {'applicant': ('decide_answers',)}


def tools_for(role, window=None):
    return TOOLSETS[role](window)
