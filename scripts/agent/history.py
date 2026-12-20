#!/usr/bin/env python3
"""History processor that keeps a long agent run inside the model's context. Pass it to an agent with
agents.history_kwargs(). It runs before every model request, and its output replaces the stored history.

What it does, in order:
  1. keeps the newest `keep_images` images (screenshots, in tool results or user messages) and replaces older ones
     with a short note,
  2. once the history passes `stub_at` of the context window, replaces old tool outputs by a stub (tool name and size,
     plus the first lines) until it is down to `stub_to`: outputs over `big_chars` first, then smaller ones, oldest
     first,
  3. still over `summary_at` of the window: replaces the oldest steps by a one-line-per-call summary until the history is
     down to `stub_to`. Tool calls and their results are always kept or dropped together.
Each step starts at a high mark and ends at a lower one, so it runs rarely and the messages before the newest ones stay
unchanged between requests (the provider's prompt cache keeps matching them). The window is shared with the instructions
and tool definitions (`overhead_tokens`) and the model's answer, which is why the marks are below 100%.

Never cut: the first message (the task), the summary, and the newest tool result. The newest `keep_steps` results and
the newest result of each tool in `keep_latest` (a plan that later steps act on) are cut only when nothing else is left
to cut.
"""
import dataclasses
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
import llm  # noqa: E402,F401  (sets the pydantic-ai environment before it is imported)
from pydantic_ai.messages import (BinaryContent, ModelRequest, ModelResponse, TextPart, ToolCallPart,  # noqa: E402
                                  ToolReturnPart, UserPromptPart)

IMAGE_TOKENS = 1500
DEFAULT_WINDOW = 100000
MIN_ROOM = 0.15  # least share of the window the history may use, however large the instructions are
SUMMARY_MARK = 'Summary of the earlier steps'


def text_tokens(text):
    """Rough size of a text: four characters a token."""
    return len(text) // 4


def _has_image(content):
    if isinstance(content, BinaryContent):
        return True
    return isinstance(content, (list, tuple)) and any(isinstance(c, BinaryContent) for c in content)


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        return ' '.join(_text(c) for c in content if not isinstance(c, BinaryContent))
    return '' if isinstance(content, BinaryContent) else str(content)


def estimate_tokens(messages):
    """Rough size of the messages: text_tokens for text, 1500 per image."""
    n = 0
    for m in messages:
        for p in m.parts:
            c = getattr(p, 'content', None)
            if p.part_kind == 'tool-call':
                n += text_tokens(str(p.args)) + 10
            elif _has_image(c):
                n += IMAGE_TOKENS * (sum(isinstance(x, BinaryContent) for x in c) if isinstance(c, (list, tuple)) else 1) + text_tokens(_text(c))
            else:
                n += text_tokens(_text(c)) + 5
    return n


def _map_parts(messages, fn):
    """Apply fn to every tool return and user prompt part."""
    out = []
    for m in messages:
        if isinstance(m, ModelRequest) and any(isinstance(p, (ToolReturnPart, UserPromptPart)) for p in m.parts):
            m = dataclasses.replace(m, parts=[fn(p) if isinstance(p, (ToolReturnPart, UserPromptPart)) else p for p in m.parts])
        out.append(m)
    return out


def _replace(part, content):
    return dataclasses.replace(part, content=content)


def drop_old_images(messages, keep_images):
    """Keep the newest `keep_images` images, whether in a tool result or in a user message (where tools put them)."""
    seen = 0
    old = set()
    for m in reversed(messages):
        for p in reversed(m.parts):
            if isinstance(p, (ToolReturnPart, UserPromptPart)) and _has_image(p.content):
                seen += 1
                if seen > keep_images:
                    old.add(id(p))

    def stub(p):
        if id(p) not in old:
            return p
        if isinstance(p.content, (list, tuple)):  # keep the text, drop the pictures
            return _replace(p, [c for c in p.content if not isinstance(c, BinaryContent)] + ['[older image removed]'])
        return _replace(p, '[older image removed]')
    return _map_parts(messages, stub)


STUB_MARK = '[output cut to save space'


def stub_text(p, head=200):
    c = p.content
    return '%s of %s: %d characters; start:]\n%s' % (STUB_MARK, p.tool_name, len(c), c[:head])


def stub_old_outputs(messages, keep_steps, keep_latest, big_chars, target_tokens, overhead_tokens=0):
    """Replace old tool outputs by stubs, oldest first, until the estimate (plus overhead_tokens) is at most
    target_tokens. Order: outputs over big_chars, then those over 500 characters, then the newest keep_steps
    results and the newest of each keep_latest tool (oldest first). The newest result is never cut."""
    rets = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
    recent = {id(p) for p in rets[len(rets) - keep_steps:]} if keep_steps > 0 else set()
    never = {id(p) for p in rets[-1:]}
    for name in keep_latest:
        last = [p for p in rets if p.tool_name == name]
        if last:
            never.add(id(last[-1]))
    free = [p for p in rets if id(p) not in recent and id(p) not in never]
    late = [p for p in rets if id(p) in recent and id(p) not in never]
    total = estimate_tokens(messages) + overhead_tokens
    done = set()
    for group, floor in ((free, big_chars), (free, 500), (late, 500)):
        for p in group:
            if total <= target_tokens:
                break
            if isinstance(p.content, str) and len(p.content) > floor and id(p) not in done and not p.content.startswith(STUB_MARK):
                total -= text_tokens(p.content) - text_tokens(stub_text(p))
                done.add(id(p))
    return _map_parts(messages, lambda p: _replace(p, stub_text(p)) if id(p) in done else p)


def _summary_line(call, ret):
    r = _text(ret.content).strip().splitlines() if ret is not None else []
    arg = ' '.join(str(call.args if not isinstance(call.args, dict) else ' '.join(map(str, call.args.values()))).split())[:140]
    return '- %s(%s) -> %s' % (call.tool_name, arg, (r[0][:100] if r else 'no result'))


def _newest_pair(messages, end, name):
    """Indexes (response, request) of the newest call of tool `name` before `end` and the message holding its result."""
    for i in range(end - 1, 0, -1):
        m = messages[i]
        ids = [p.tool_call_id for p in m.parts if isinstance(p, ToolCallPart) and p.tool_name == name] if isinstance(m, ModelResponse) else []
        if ids:
            for j in range(i + 1, end):
                if any(isinstance(p, ToolReturnPart) and p.tool_call_id in ids for p in messages[j].parts):
                    return i, j
            return None
    return None


def _summarize(messages, keep_tail, keep_latest):
    """messages with everything before the newest keep_tail messages replaced by a summary, or None if nothing can be cut.
    The newest call and result of each keep_latest tool are moved in front of the kept part."""
    cut = next((i for i in range(len(messages) - keep_tail, 1, -1) if isinstance(messages[i], ModelResponse)), None)
    if cut is None or cut <= 1:
        return None
    pairs = [_newest_pair(messages, cut, name) for name in keep_latest]
    moved = sorted({i for pr in pairs if pr for i in pr})
    dropped = [m for i, m in enumerate(messages[1:cut], 1) if i not in moved]
    rets = {p.tool_call_id: p for m in dropped for p in m.parts if isinstance(p, ToolReturnPart)}
    lines = [_summary_line(p, rets.get(p.tool_call_id)) for m in dropped if isinstance(m, ModelResponse)
             for p in m.parts if isinstance(p, ToolCallPart)]
    notes = [p.content for m in dropped if isinstance(m, ModelResponse) for p in m.parts if isinstance(p, TextPart) and p.content.strip()]
    first = messages[0]
    old = [p for p in first.parts if isinstance(p, UserPromptPart) and isinstance(p.content, str) and p.content.startswith(SUMMARY_MARK)]
    before = [l for p in old for l in p.content.splitlines()[1:] if l.startswith('- ') and not l.startswith('- note: ')]
    text = SUMMARY_MARK + ' (cut to save space):\n' + '\n'.join((before + lines)[-60:] + ['- note: ' + n[:200] for n in notes[-5:]])
    head = ModelRequest(parts=[p for p in first.parts if p not in old] + [UserPromptPart(content=text)])
    return [head] + [messages[i] for i in moved] + messages[cut:]


def summarize_old(messages, target_tokens, keep_tail, keep_latest=()):
    """Replace the oldest steps by a summary until the estimate is at most target_tokens. The newest keep_tail messages
    stay; when that is not enough fewer are kept, down to the newest call and result. The newest call and result of
    each keep_latest tool always stay."""
    if estimate_tokens(messages) <= target_tokens:
        return messages
    best = messages
    for tail in range(keep_tail, 1, -2):
        out = _summarize(messages, tail, keep_latest)
        if out is not None:
            best = out
            if estimate_tokens(best) <= target_tokens:
                break
    return best


def limits(window, overhead_tokens, stub_at, stub_to, summary_at):
    """(stub trigger, stub target, summary trigger) as token counts of the history alone. The window is shared with the
    overhead; when the overhead leaves too little, the history still gets MIN_ROOM of the window."""
    target = max(stub_to * window - overhead_tokens, MIN_ROOM * window)
    trigger = max(stub_at * window - overhead_tokens, target * 1.4)
    return trigger, target, max(summary_at * window - overhead_tokens, trigger * 1.3)


def make_processor(window=DEFAULT_WINDOW, overhead_tokens=0, keep_latest=(), keep_images=3, keep_steps=6, big_chars=8000,
                   stub_at=0.5, stub_to=0.35, summary_at=0.75):
    """The history processor (a plain function of the message list). window: the model's context window in tokens;
    overhead_tokens: what the model also receives (instructions, tool definitions)."""
    trigger, target, summary = limits(window, overhead_tokens, stub_at, stub_to, summary_at)

    def process(messages):
        m = drop_old_images(list(messages), keep_images)
        if estimate_tokens(m) > trigger:
            m = stub_old_outputs(m, keep_steps, keep_latest, big_chars, target)
        if estimate_tokens(m) > summary:
            m = summarize_old(m, target, 2 * keep_steps, keep_latest)
        return m
    return process
