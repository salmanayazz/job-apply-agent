#!/usr/bin/env python3
"""The pipeline's agents: screener, tailor and applicant, plus the applicant's helper, the answerer.

Each role is a Pydantic AI agent made from its prompt file (prompts/), its tools (tools.py), a typed output, a request
limit and a wall-clock limit. run_role() runs one and never raises: it returns a Result with the output or the error.

  screener   prompts/screener_prompt.md          decides queue or reject for one listing (graduation, degree, preferences)
  tailor     prompts/pipeline_tailor_prompt.md   makes the tailored resume copy and validates it
  applicant  prompts/navigator_prompt.md         the navigator: opens the listing, signs in, moves between pages, submits
  answerer   prompts/answerer_prompt.md          decides the answer to every question on one form page (no browser)
The applicant calls the answerer through its decide_answers tool (fill_page.py); it shares the applicant's usage limits and run log.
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
import fill_page  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

PROMPTS = os.path.join(config.REPO, 'prompts')
PROMPT_FILES = {'screener': 'screener_prompt.md', 'tailor': 'pipeline_tailor_prompt.md', 'applicant': 'navigator_prompt.md',
                'answerer': 'answerer_prompt.md'}
# Model requests allowed and wall-clock seconds per run (the applicant's budget.py clock is 15 minutes). The answerer's
# limits are per call; decide_answers also caps them by what the applicant has left. A page takes one answerer
# call (and again if the page changes), so the applicant's time covers several pages.
LIMITS = {'screener': (15, 300), 'tailor': (80, 1200), 'applicant': (300, 2700), 'answerer': (20, 150)}


class ScreenerOut(BaseModel):
    decision: Literal['queue', 'reject']
    reason: str = Field(description='one short sentence; for a reject, quote the posting')
    grad_window: str = Field(default='', description='the graduation limits the posting states, or empty')


class TailorOut(BaseModel):
    result: Literal['TAILORED', 'UNCHANGED', 'FAILED']
    folder: str = ''
    validation: str = Field(default='', description='PASS or FAIL, then the fill and free space the last validation printed')
    courses: str = ''
    projects: str = ''
    skills: str = ''
    why: str = ''


class ApplicantOut(BaseModel):
    status: Literal['APPLIED', 'INELIGIBLE', 'BLOCKED', 'FAILED', 'UNCONFIRMED']
    reason: str
    apply_page_url: str = ''
    fields_fixed: list[str] = []
    step: str = ''
    debug_dir: str = ''
    missing_fields: list[str] = Field(default=[], description='for BLOCKED on a fact the profile lacks: the field labels as shown')
    cause: Literal['site', 'agent', ''] = Field(default='', description=(
        'for FAILED: site when the site, account, email or CAPTCHA stopped the application whatever you did; '
        'agent when the problem was in how you handled the page; empty for any other status'))


class Answer(BaseModel):
    ref: str = Field(description='the question ref from the input')
    label: str = ''
    action: Literal['set', 'keep', 'skip'] = Field(description='set: change the field to value; keep: it already shows the right value; skip: leave it')
    value: str = Field(default='', description='for set: the exact value; for several picks, one pick per line')
    why: str = Field(default='', description='the source of the value, in a few words')


class Problem(BaseModel):
    label: str = Field(description='the field label as shown')
    kind: Literal['missing_fact', 'must_not_guess', 'other']
    detail: str = ''


class AnswererOut(BaseModel):
    answers: list[Answer]
    problems: list[Problem] = []


OUTPUTS = {'screener': ScreenerOut, 'tailor': TailorOut, 'applicant': ApplicantOut, 'answerer': AnswererOut}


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


def prompt_text(role):
    with open(os.path.join(PROMPTS, PROMPT_FILES[role]), encoding='utf-8') as f:
        return f.read()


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


def history_kwargs(role='screener'):
    """Agent keyword arguments that install the history processor (history.py); none for a role without tools, whose
    context never grows."""
    from pydantic_ai.capabilities import ProcessHistory
    window = context_tokens(role)
    tool_list = tools.tools_for(role, window)
    if not tool_list:
        return {}
    opts = {'overhead_tokens': overhead_tokens(role, tool_list), 'keep_latest': tools.KEEP_LATEST.get(role, ())}
    if window:
        opts['window'] = window
    return {'capabilities': [ProcessHistory(history.make_processor(**opts))]}


def build_agent(role, model=None, settings=None, variant=''):
    """The agent for a role. model/settings default to the role's configured model (llm.model_for; variant 'retry' for the retry model)."""
    from pydantic_ai import Agent
    if model is None:
        model, settings = llm.model_for(role, variant)
    return Agent(model, instructions=prompt_text(role), output_type=OUTPUTS[role], tools=tools.tools_for(role, context_tokens(role)),
                 deps_type=fill_page.FillDeps, model_settings=settings or None, retries=2, **history_kwargs(role))


def listing_task(row, run_log='', extra=''):
    """The task message for a role: the listing's fields (a queue row dict) and anything else the role needs."""
    lines = ['Company: %s' % row.get('company', ''), 'Role: %s' % row.get('title', ''), 'Location: %s' % row.get('location', ''),
             'Country: %s' % row.get('country', ''), 'Listing URL: %s' % row.get('url', ''),
             'URL key: %s' % (row.get('uk') or row.get('url', '')), 'Role key: %s' % row.get('rk', ''),
             'Source: %s' % row.get('source', '')]
    if run_log:
        lines.append('Run log file: %s' % run_log)
    return '\n'.join(lines) + (('\n\n' + extra) if extra else '')


def model_label(role, model, variant=''):
    """The model's name for the run log."""
    if model is not None:
        return getattr(model, 'model_name', None) or str(model)
    try:
        return llm_settings.role(role, variant)['model']
    except Exception:
        return ''


def run_role(role, task, model=None, settings=None, seconds=None, variant='', helpers=None, runner=None, row=None):
    """Run a role on a task. Returns a Result; an error (model, limit, timeout, bad output) is in Result.error.
    variant 'retry' runs the applicant, and its answerer, on the retry model. row: the listing, for
    decide_answers. The run is logged as it goes (agent_log.py). helpers ({'answerer': model}) and runner
    (replaces how the page tools run browser scripts) are for the selftests."""
    from pydantic_ai import UsageLimits
    requests, secs = LIMITS[role]
    t0 = time.time()
    rl = agent_log.RunLog(role, task, model_label(role, model, variant))
    try:
        agent = build_agent(role, model, settings, variant)
        deps = fill_page.FillDeps(task=task, row=row or {}, variant=variant, models=helpers or {}, log=rl,
                                  runner=runner or fill_page.default_runner, request_limit=requests,
                                  deadline=time.monotonic() + (seconds or secs))

        async def go():
            async with agent.iter(task, deps=deps, usage_limits=UsageLimits(request_limit=requests)) as run:
                async for node in run:
                    rl.node(node)
            return run.result
        r = asyncio.run(asyncio.wait_for(go(), seconds or secs))
        u = r.usage
        res = Result(output=r.output, requests=u.requests, tool_calls=u.tool_calls, seconds=time.time() - t0)
    except asyncio.TimeoutError:
        res = Result(error='timed out after %d s' % (seconds or secs), seconds=time.time() - t0)
    except Exception as e:
        res = Result(error=('%s: %s' % (type(e).__name__, e))[:500], seconds=time.time() - t0)
    res.log = rl.ref
    rl.end(res)
    return res
