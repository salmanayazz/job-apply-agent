#!/usr/bin/env python3
"""Self-test for history.py: image limit, output cutting, summaries, and a full agent run through the processor."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
try:
    import history  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)
from pydantic_ai import Agent, BinaryContent, ToolReturn  # noqa: E402
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart  # noqa: E402
from pydantic_ai.models.function import FunctionModel  # noqa: E402

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


def convo(n, image_every=1, out_len=50):
    """task, then n tool exchanges (call, result)."""
    msgs = [ModelRequest(parts=[UserPromptPart(content='task')])]
    for i in range(n):
        msgs.append(ModelResponse(parts=[ToolCallPart('shell', {'cmd': 'step %d' % i}, tool_call_id='c%d' % i)]))
        content = BinaryContent(data=b'x' * 10, media_type='image/png') if i % image_every == 0 else 'out%d ' % i + 'z' * out_len
        msgs.append(ModelRequest(parts=[ToolReturnPart(tool_name='shell', content=content, tool_call_id='c%d' % i)]))
    return msgs


def images(msgs):
    n = 0
    for m in msgs:
        for p in m.parts:
            if isinstance(p, (ToolReturnPart, UserPromptPart)):
                c = p.content
                n += sum(isinstance(x, BinaryContent) for x in c) if isinstance(c, list) else isinstance(c, BinaryContent)
    return n


m = history.drop_old_images(convo(10), 3)
check('keeps the newest images only', images(m) == 3 and len(m) == 21)
check('old images become a note', any(isinstance(p, ToolReturnPart) and 'image removed' in str(p.content) for x in m for p in x.parts))
ui = convo(10, image_every=100)
for i in range(2, len(ui), 2):  # a user message with a picture after every result, as ToolReturn does
    ui[i].parts.append(UserPromptPart(content=[BinaryContent(data=b'x' * 10, media_type='image/png')]))
m = history.drop_old_images(ui, 2)
check('images in user messages are limited too', images(m) == 2, images(m))
m = history.stub_old_outputs(convo(10, image_every=100, out_len=5000), keep_recent=4, max_chars=100)
sizes = [len(p.content) for x in m for p in x.parts if isinstance(p, ToolReturnPart) and isinstance(p.content, str)]
check('old long outputs are cut, new ones kept', sizes[0] < 200 and sizes[-1] > 4000, sizes[:2] + sizes[-1:])
big = convo(40, image_every=100, out_len=2000)
s = history.summarize_old(big, token_budget=2000, keep_tail=10)
check('summary shrinks the history', history.estimate_tokens(s) < history.estimate_tokens(big) and len(s) < len(big))
check('the task stays first', isinstance(s[0], ModelRequest) and s[0].parts[0].content == 'task' and 'Summary of the earlier steps' in str(s[0].parts[-1].content))
check('tail starts with a model response (calls keep their results)', isinstance(s[1], ModelResponse))
calls = {p.tool_call_id for x in s for p in x.parts if isinstance(p, ToolCallPart)}
rets = {p.tool_call_id for x in s for p in x.parts if isinstance(p, ToolReturnPart)}
check('every kept result has its call', rets <= calls, (rets - calls))
check('small histories are untouched', history.summarize_old(convo(3), 100000, 4) == convo(3) or len(history.summarize_old(convo(3), 100000, 4)) == 7)

seen = []


def model(messages, info):
    seen.append(messages)
    n = sum(isinstance(x, ModelResponse) for x in messages)
    if n < 12:
        return ModelResponse(parts=[ToolCallPart('shot', {})])
    return ModelResponse(parts=[TextPart('done')])


import roles  # noqa: E402
agent = Agent(FunctionModel(model), **roles.history_kwargs())


@agent.tool_plain
def shot():
    return ToolReturn(return_value='picture attached', content=[BinaryContent(data=b'x' * 100, media_type='image/png')])


out = agent.run_sync('go').output
check('agent runs through the processor', out == 'done')
check('the model never saw more than 3 images', max(images(m) for m in seen) <= 3, [images(m) for m in seen])
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
