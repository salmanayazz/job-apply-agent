#!/usr/bin/env python3
"""The tailor's and the screener's tools. The tailor edits only its own copy of resume.tex (the folder resume_tailor.py
makes for this listing) by exact text replacement, and resume_tailor.py's validation still decides whether the copy is
used. Nothing else on disk is reachable.

  tailor:   resume_source, course_names, transcript, variants, start_copy, read_copy, edit_copy, validate
  screener: graduation_date
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import tools  # noqa: E402
from tools import listing_of, trim  # noqa: E402
from pydantic_ai import RunContext  # noqa: E402

MAX_VALIDATIONS = 8
SOURCE_LIMIT = 60000


def _run(ctx, *args, timeout=120):
    code, text = tools.script(listing_of(ctx), 'resume_tailor.py', *args, timeout=timeout)
    text = trim(text.strip(), SOURCE_LIMIT)
    return text if code == 0 else '%s\n[exit %s]' % (text, code)


def _folder(ctx):
    import resume_tailor
    L = listing_of(ctx)
    return resume_tailor.folder_of(L.row.get('uk') or L.row.get('url', ''))


def _copy(ctx):
    return os.path.join(_folder(ctx), 'resume.tex')


def resume_source(ctx: RunContext[tools.Run]) -> str:
    """The master resume.tex, commented lines included (a line starting with % is not on the resume)."""
    import portfolio
    try:
        with open(portfolio.RESUME_TEX, encoding='utf-8') as f:
            return trim(f.read(), SOURCE_LIMIT)
    except OSError as e:
        return 'error: %s' % e


def course_names(ctx: RunContext[tools.Run]) -> str:
    """The only course names the Coursework line may use, each with the transcript codes behind it."""
    return _run(ctx, 'courses')


def transcript(ctx: RunContext[tools.Run]) -> str:
    """The transcript's courses (code, name, grade), to confirm a course was taken."""
    return _run(ctx, 'transcript')


def variants(ctx: RunContext[tools.Run]) -> str:
    """The bullets that look like versions of the same statement (show only one of each)."""
    return _run(ctx, 'variants')


def start_copy(ctx: RunContext[tools.Run]) -> str:
    """Make (or reset to the master) this listing's working copy of resume.tex."""
    L = listing_of(ctx)
    return _run(ctx, 'start', L.row.get('uk') or L.row.get('url', '')) + '\n(edit it with edit_copy; read it with read_copy)'


def read_copy(ctx: RunContext[tools.Run]) -> str:
    """The working copy as it is now."""
    try:
        with open(_copy(ctx), encoding='utf-8') as f:
            return trim(f.read(), SOURCE_LIMIT)
    except OSError:
        return 'error: no working copy yet; call start_copy'


def edit_copy(ctx: RunContext[tools.Run], old: str, new: str, replace_all: bool = False) -> str:
    """Replace exact text in the working copy. old must occur exactly once (or set replace_all). Use it to add or remove
    a leading % (comment a line out or back in), reorder lines, or edit the Coursework and Technical Skills lines."""
    path = _copy(ctx)
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except OSError:
        return 'error: no working copy yet; call start_copy'
    n = text.count(old) if old else 0
    if n == 0:
        return 'error: the old text is not in the copy (it must match exactly, spaces and line breaks included)'
    if n > 1 and not replace_all:
        return 'error: the old text occurs %d times; include more of the surrounding lines, or set replace_all' % n
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text.replace(old, new) if replace_all else text.replace(old, new, 1))
    return 'replaced %d occurrence%s' % (n if replace_all else 1, '' if (n if replace_all else 1) == 1 else 's')


def validate(ctx: RunContext[tools.Run]) -> str:
    """Check every rule, compile and measure the page. Only a PASS lets the application use the copy; any later edit
    withdraws it. At most 8 validations."""
    L = listing_of(ctx)
    L.counts['validate'] += 1
    if L.counts['validate'] > MAX_VALIDATIONS:
        return 'refused: %d validations already; finish (reset with start_copy if the last one failed)' % MAX_VALIDATIONS
    return _run(ctx, 'validate', _folder(ctx), timeout=240)


def graduation_date(ctx: RunContext[tools.Run], on_or_after: str = '', on_or_before: str = '') -> str:
    """The graduation date to state for a posting's limits ("Mon YYYY", e.g. "May 2028"; leave a limit empty when the
    posting sets none): of the dates in the owner's range, the one closest to the default that meets them. NONE when no
    date does (a real graduation block)."""
    args = ['pick'] + (['--on-or-after', on_or_after] if on_or_after else []) + (['--on-or-before', on_or_before] if on_or_before else [])
    code, text = tools.script(listing_of(ctx), 'resume_variant.py', *args, timeout=180)
    return trim(text.strip(), 2000)


TOOLSETS = {
    'tailor': [resume_source, course_names, transcript, variants, start_copy, read_copy, edit_copy, validate],
    'screener': [graduation_date],
}
