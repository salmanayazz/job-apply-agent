#!/usr/bin/env python3
"""History processor that keeps a long agent run inside the model's context. Pass it to an agent with
roles.history_kwargs(). It runs before every model request and

  1. keeps the newest `keep_images` images (screenshots, in tool results or user messages) and replaces older ones
     with a short note,
  2. cuts long tool outputs that are not among the newest messages down to their first lines,
  3. past `token_budget` (estimated), replaces the oldest steps with a one-line-per-call summary, keeping the task
     (the first message) and the newest messages. Tool calls and their results are always kept or dropped together.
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
    """Rough size: four characters a token, 1500 per image."""
    n = 0
    for m in messages:
        for p in m.parts:
            c = getattr(p, 'content', None)
            if p.part_kind == 'tool-call':
                n += len(str(p.args)) // 4 + 10
            elif _has_image(c):
                n += IMAGE_TOKENS * (sum(isinstance(x, BinaryContent) for x in c) if isinstance(c, (list, tuple)) else 1) + len(_text(c)) // 4
            else:
                n += len(_text(c)) // 4 + 5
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


def stub_old_outputs(messages, keep_recent, max_chars):
    """Cut tool outputs longer than max_chars unless they are in the newest `keep_recent` messages."""
    old = {id(p) for m in messages[:max(0, len(messages) - keep_recent)] for p in m.parts}

    def cut(p):
        c = p.content
        if id(p) in old and isinstance(c, str) and len(c) > max_chars:
            return _replace(p, c[:max_chars] + '\n[%d more characters of this output were cut]' % (len(c) - max_chars))
        return p
    return _map_parts(messages, cut)


def _summary_line(call, ret):
    r = _text(ret.content).strip().splitlines() if ret is not None else []
    arg = ' '.join(str(call.args if not isinstance(call.args, dict) else ' '.join(map(str, call.args.values()))).split())[:140]
    return '- %s(%s) -> %s' % (call.tool_name, arg, (r[0][:100] if r else 'no result'))


def summarize_old(messages, token_budget, keep_tail):
    """Replace the oldest steps by a summary until the estimate fits token_budget (or only keep_tail messages remain)."""
    if estimate_tokens(messages) <= token_budget or len(messages) <= keep_tail + 2:
        return messages
    cut = next((i for i in range(len(messages) - keep_tail, 1, -1) if isinstance(messages[i], ModelResponse)), None)
    if cut is None:
        return messages
    dropped, kept = messages[1:cut], messages[cut:]
    rets = {p.tool_call_id: p for m in dropped for p in m.parts if isinstance(p, ToolReturnPart)}
    lines = [_summary_line(p, rets.get(p.tool_call_id)) for m in dropped if isinstance(m, ModelResponse)
             for p in m.parts if isinstance(p, ToolCallPart)]
    notes = [p.content for m in dropped if isinstance(m, ModelResponse) for p in m.parts if isinstance(p, TextPart) and p.content.strip()]
    text = 'Summary of the earlier steps (cut to save space):\n' + '\n'.join(lines[-60:] + ['- note: ' + n[:200] for n in notes[-5:]])
    first = messages[0]
    head = ModelRequest(parts=list(first.parts) + [UserPromptPart(content=text)])
    return [head] + kept


def make_processor(keep_images=3, keep_recent=8, max_output_chars=1500, token_budget=60000):
    """The history processor (a plain function of the message list)."""
    def process(messages):
        m = drop_old_images(list(messages), keep_images)
        m = stub_old_outputs(m, keep_recent, max_output_chars)
        return summarize_old(m, token_budget, keep_recent)
    return process
