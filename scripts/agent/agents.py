#!/usr/bin/env python3
"""The pipeline's agents. Each role is a Pydantic AI agent made from its prompt (prompts/<role>_prompt.md plus the shared
prompts/common.md), its typed tools, a typed output and its limits.

  screener   decides queue or reject for one listing (graduation, degree, preferences)
  applicant  the parent for one listing: eligibility, rulings on unsure answers and problems, approves Submit, final
             status. It never touches the page; its tools run the helpers below and check their work in code
  navigator  opens the listing, finds the apply route, saves the posting, signs in, presses Next, and Submit once approved
  tailor     tailors the resume copy for this listing (runs inside choose_resume, before the 15 minute clock)
  scout      lists what the form page asks and which questions are required
  decider    decides the answers from the profile, resume and posting (no browser)
  filler     sets the answers code could not set by itself, only the ones in its brief

run_role() runs a top-level role (screener, applicant) and never raises: it returns a Result. run_helper() runs a helper
inside the applicant's listing; a helper's run can be continued later as a session (applicant.ask).
"""
import asyncio
import dataclasses
import json
import os
import sys
import time
from typing import Literal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import llm  # noqa: E402  (sets the pydantic-ai environment before it is imported)
import llm_settings  # noqa: E402
import history  # noqa: E402
import agent_log  # noqa: E402
import tools  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

PROMPTS = os.path.join(config.REPO, 'prompts')
COMMON = 'common.md'
ROLES = ('screener', 'applicant', 'navigator', 'tailor', 'scout', 'decider', 'filler')
HELPERS = ('navigator', 'tailor', 'scout', 'decider', 'filler')
# Per run: model requests, wall-clock seconds, tool calls (None: no tools). The applicant's run also covers the tailor
# (before the clock) and the 15 minute clock; a helper also never runs past the listing's time left.
LIMITS = {'screener': (15, 300, 10), 'applicant': (120, 3300, 150), 'navigator': (60, 420, 80), 'tailor': (80, 1200, 120),
          'scout': (12, 150, 15), 'decider': (6, 180, None), 'filler': (30, 300, 50)}
MAX_HELPER_REQUESTS = 500   # all helpers of one listing together
MAX_ASKS = 3                # follow-ups per session


# ---- typed outputs ----------------------------------------------------------------------------------------------------

class ScreenerOut(BaseModel):
    decision: Literal['queue', 'reject']
    reason: str = Field(description='one short sentence; for a reject, quote the posting')
    grad_window: str = Field(default='', description='the graduation limits the posting states, or empty')


class TailorOut(BaseModel):
    result: Literal['TAILORED', 'UNCHANGED', 'FAILED']
    validation: str = Field(default='', description='PASS or FAIL, then the fill and free space the last validation printed')
    courses: str = ''
    projects: str = ''
    skills: str = ''
    why: str = ''


class ApplicantOut(BaseModel):
    status: Literal['APPLIED', 'INELIGIBLE', 'BLOCKED', 'FAILED', 'UNCONFIRMED']
    reason: str = Field(description='one short sentence naming the exact blocker or result')
    detail: str = Field(default='', description='for FAILED, BLOCKED, UNCONFIRMED: the numbered problems and what was tried')
    step: str = Field(default='', description='stage reached')
    apply_page_url: str = ''
    fields_fixed: list[str] = []
    missing_fields: list[str] = Field(default=[], description='for BLOCKED on a fact the profile lacks: the field labels as shown')
    cause: Literal['site', 'agent', ''] = Field(default='', description=(
        'for FAILED: site when the site, account, email or CAPTCHA stopped the application whatever was done; '
        'agent when the problem was in how the page was handled; empty for any other status'))


class NavigatorOut(BaseModel):
    state: Literal['done', 'closed', 'already_applied', 'aggregator_only', 'signin_missing', 'signin_rejected', 'no_code',
                   'verify_link_offsite', 'captcha', 'two_factor', 'submitted', 'validation_errors', 'not_confirmed',
                   'stuck', 'failed'] = Field(description='done: the goal is reached; otherwise what stopped it')
    url: str = Field(default='', description='the page it ended on')
    notes: str = Field(default='', description='what the page shows and what was done, briefly; messages quoted exactly')


class ScoutRequired(BaseModel):
    id: str
    required: Literal['yes', 'no', 'unknown']


class ScoutSeen(BaseModel):
    id: str
    value: str = Field(description='what the screenshot shows chosen or typed for it')


class ScoutNew(BaseModel):
    label: str
    kind: str = Field(description='the kind of control, e.g. a row of option tiles, a slider, a star rating')
    where: str = Field(description='where it is: the screenshot id and x,y, or the text near it')
    options: list[str] = []
    required: Literal['yes', 'no', 'unknown'] = 'unknown'


class ScoutOut(BaseModel):
    required: list[ScoutRequired] = Field(default=[], description='only questions whose required state differs from the list')
    seen: list[ScoutSeen] = Field(default=[], description='values the list cannot read but the screenshot shows')
    new_questions: list[ScoutNew] = Field(default=[], description='questions on the screenshot that the list misses')
    last_page: Literal['yes', 'no', 'unknown'] = 'unknown'
    notes: str = Field(default='', description='overlays, repeatable sections, messages, anything odd, briefly')


class Answer(BaseModel):
    id: str = Field(description='the question id from the input')
    label: str = ''
    action: Literal['set', 'keep', 'skip'] = Field(description='set: change the field to value; keep: it already shows the right value; skip: leave it')
    value: str = Field(default='', description='for set: the exact value; for several picks, one pick per line')
    why: str = Field(default='', description='the source of the value, in a few words')
    sure: bool = Field(default=True, description='false when the answer is inferred or is a kind the applicant rules on')


class Problem(BaseModel):
    id: str = ''
    label: str = Field(description='the field label as shown')
    kind: Literal['missing_fact', 'must_not_guess', 'other']
    detail: str = ''


class DeciderOut(BaseModel):
    answers: list[Answer]
    problems: list[Problem] = []


class Skipped(BaseModel):
    id: str
    why: str


class FillerOut(BaseModel):
    status: Literal['done', 'stopped'] = Field(description='stopped: a page-wide problem; reason says which')
    reason: str = ''
    set: list[str] = Field(default=[], description='ids of the questions set')
    skipped: list[Skipped] = []
    new_questions: list[str] = Field(default=[], description='labels of questions that appeared while filling')


OUTPUTS = {'screener': ScreenerOut, 'applicant': ApplicantOut, 'navigator': NavigatorOut, 'tailor': TailorOut,
           'scout': ScoutOut, 'decider': DeciderOut, 'filler': FillerOut}


@dataclasses.dataclass
class Result:
    output: object = None
    error: str = ''
    requests: int = 0
    tool_calls: int = 0
    seconds: float = 0.0
    log: str = ''  # the run's log, as 'role/id' (agent_log.py)

    @property
    def ok(self):
        return self.output is not None


class OutOfBudget(Exception):
    """A helper cannot run: the listing is out of time or requests."""


# ---- building -----------------------------------------------------------------------------------------------------------

def prompt_text(role):
    parts = []
    for name in (COMMON, '%s_prompt.md' % role):
        with open(os.path.join(PROMPTS, name), encoding='utf-8') as f:
            parts.append(f.read().strip())
    return '\n\n'.join(parts) + '\n'


def tools_for(role):
    import browser_tools
    import resume_tools
    import applicant
    return list({**browser_tools.TOOLSETS, **resume_tools.TOOLSETS, **applicant.TOOLSETS}.get(role, []))


KEEP_LATEST = {'applicant': ('fill_page', 'rule')}  # tools whose newest result the history keeps in full


def context_tokens(role):
    """The context window of a role's model as set in Settings (the applicant), else None for the default."""
    return llm_settings.pipeline()['context_tokens'] if role == 'applicant' else None


def overhead_tokens(role, tool_list):
    """Rough size of what every request carries besides the history: the instructions, the tool definitions and the
    output schema."""
    from pydantic_ai import Tool
    n = history.text_tokens(prompt_text(role)) + history.text_tokens(json.dumps(OUTPUTS[role].model_json_schema()))
    for f in tool_list:
        d = Tool(f).tool_def
        n += history.text_tokens(d.name + (d.description or '') + json.dumps(d.parameters_json_schema))
    return n


def history_kwargs(role):
    """Agent keyword arguments that install the history processor (history.py); none for a role without tools."""
    from pydantic_ai.capabilities import ProcessHistory
    tool_list = tools_for(role)
    if not tool_list:
        return {}
    opts = {'overhead_tokens': overhead_tokens(role, tool_list), 'keep_latest': KEEP_LATEST.get(role, ())}
    window = context_tokens(role)
    if window:
        opts['window'] = window
    return {'capabilities': [ProcessHistory(history.make_processor(**opts))]}


def build_agent(role, model=None, settings=None, variant=''):
    """The agent for a role. model/settings default to the role's configured model (variant 'retry': the retry model)."""
    from pydantic_ai import Agent
    if model is None:
        model, settings = llm.model_for(role, variant)
    return Agent(model, instructions=prompt_text(role), output_type=OUTPUTS[role], tools=tools_for(role),
                 deps_type=tools.Run, model_settings=settings or None, retries=2, **history_kwargs(role))


def listing_task(row, extra=''):
    """The task message for a role: the listing's fields (a queue row dict) and anything else the role needs."""
    lines = ['Company: %s' % row.get('company', ''), 'Role: %s' % row.get('title', ''), 'Location: %s' % row.get('location', ''),
             'Country: %s' % row.get('country', ''), 'Listing URL: %s' % row.get('url', ''), 'Source: %s' % row.get('source', '')]
    return '\n'.join(lines) + (('\n\n' + extra) if extra else '')


def model_label(role, model, variant=''):
    """The model's name for the run log."""
    if model is not None:
        return getattr(model, 'model_name', None) or str(model)
    try:
        return llm_settings.role(role, variant)['model']
    except Exception:
        return ''


# ---- running ------------------------------------------------------------------------------------------------------------

def run_role(role, task, model=None, settings=None, seconds=None, variant='', helpers=None, browser=None, runner=None,
             row=None, run_log=''):
    """Run a top-level role on a task. Returns a Result; an error (model, limit, timeout, bad output) is in Result.error.
    variant 'retry' runs the applicant and its helpers on the retry models. row: the listing. helpers ({role: model}),
    browser and runner (replace the browser daemon and helper scripts) are for the selftests."""
    from pydantic_ai import UsageLimits
    requests, secs, calls = LIMITS[role]
    secs = seconds or secs
    t0 = time.time()
    rl = agent_log.RunLog(role, task, model_label(role, model, variant))
    L = tools.Listing(row=row or {}, run_log=run_log, variant=variant, models=helpers or {}, log=rl, browser=browser,
                      runner=runner, deadline=time.monotonic() + secs)
    try:
        agent = build_agent(role, model, settings, variant)

        async def go():
            async with agent.iter(task, deps=tools.Run(L, role), usage_limits=UsageLimits(request_limit=requests, tool_calls_limit=calls)) as run:
                async for node in run:
                    rl.node(node)
            return run.result
        r = asyncio.run(asyncio.wait_for(go(), secs))
        u = usage_of(r)
        res = Result(output=r.output, requests=u.requests + L.requests, tool_calls=u.tool_calls, seconds=time.time() - t0)
    except asyncio.TimeoutError:
        res = Result(error='timed out after %d s' % secs, requests=L.requests, seconds=time.time() - t0)
    except Exception as e:
        res = Result(error=('%s: %s' % (type(e).__name__, e))[:500], requests=L.requests, seconds=time.time() - t0)
    res.log = rl.ref
    rl.end(res)
    return res


async def run_helper(L, role, message, session='', brief=None):
    """Run a helper inside the listing L and return its typed output. session: a name to keep (or continue) the
    conversation under. Raises OutOfBudget when the listing is out of time or requests, and the model's own errors."""
    from pydantic_ai import UsageLimits
    if L.requests >= MAX_HELPER_REQUESTS:
        raise OutOfBudget('the helpers used all %d model requests of this listing' % MAX_HELPER_REQUESTS)
    requests, seconds, calls = LIMITS[role]
    seconds = min(seconds, tools.seconds_left(L) - 15)
    if seconds < 10:
        raise OutOfBudget('out of time for this listing')
    model, settings = (L.models[role], None) if role in L.models else llm.model_for(role, L.variant)
    agent = build_agent(role, model, settings, L.variant)
    old = L.sessions.get(session) if session else None
    limits = UsageLimits(request_limit=min(requests, MAX_HELPER_REQUESTS - L.requests), tool_calls_limit=calls)
    box = {}

    async def go():
        async with agent.iter(message, deps=tools.Run(L, role, brief), message_history=old.messages if old else None,
                              usage_limits=limits) as run:
            box['run'] = run
            async for node in run:
                if L.log:
                    L.log.node(node, agent=role)
        return run.result
    try:
        result = await asyncio.wait_for(go(), seconds)
    except asyncio.TimeoutError:
        raise OutOfBudget('the %s ran out of time (%d s)' % (role, seconds))
    finally:
        run = box.get('run')
        if run is not None:
            try:
                L.requests += usage_of(run).requests
            except Exception:
                pass
    if session:
        L.sessions[session] = tools.Session(role, result.all_messages(), result.output, (old.asks + 1) if old else 0, L.pages)
    return result.output


def usage_of(run):
    """The RunUsage of a run or its result (a method in some versions of Pydantic AI, a property in others)."""
    u = run.usage
    return u if hasattr(u, 'requests') else u()


def describe(e):
    return str(e)[:300] if isinstance(e, OutOfBudget) else '%s: %s' % (type(e).__name__, str(e)[:300])
