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

def sizes_of(msgs):
    return [len(p.content) for x in msgs for p in x.parts if isinstance(p, ToolReturnPart) and isinstance(p.content, str)]


def named(msgs, i, name):
    """Give the i-th tool exchange of convo() another tool name."""
    msgs[2 * i + 1].parts[0].tool_name = name
    msgs[2 * i + 2].parts[0].tool_name = name
    return msgs


never = 0  # a target no history can reach: stub everything that may be stubbed
big_msgs = convo(12, image_every=100, out_len=20000)
m = history.stub_old_outputs(big_msgs, 3, (), 8000, never)
sz = sizes_of(m)
check('old big outputs are stubbed; only the newest 3 steps stay (the rest of a protected set goes last)', all(x < 400 for x in sz[:-3]) and sz[-1] > 19000, sz)
check('a stub names the tool and the size', 'of shell: 20' in str(m[4].parts[0].content) and 'output cut' in str(m[4].parts[0].content))
total = history.estimate_tokens(big_msgs)
m = history.stub_old_outputs(big_msgs, 3, (), 8000, total - 10000)
sz = sizes_of(m)
check('stubbing stops once it fits, oldest first', 0 < sum(x < 400 for x in sz) < 9 and sz[0] < 400 and sz[8] > 19000, sz)
m = history.stub_old_outputs(big_msgs, 3, (), 8000, total, overhead_tokens=0)
check('nothing is cut when it already fits', sizes_of(m) == sizes_of(big_msgs))

# order: a mix of big and small outputs; the target needs only some of them gone
mix = convo(12, image_every=100, out_len=1000)
mix[2].parts[0].content = 'out0 ' + 'z' * 1000  # (the first exchange of convo holds an image)
for i in (1, 4, 6, 8):  # make four of them big
    mix[2 * i + 2].parts[0].content = 'B' * 20000
sz0 = sizes_of(mix)
m = history.stub_old_outputs(mix, 2, (), 8000, history.estimate_tokens(mix) - 12000)
sz = sizes_of(m)
cut = [i for i in range(12) if sz[i] < 400]
check('stubbing goes through the big outputs oldest first and stops partway', cut == [1, 4, 6] and sz[8] > 19000, (cut, sz))
m = history.stub_old_outputs(mix, 2, (), 8000, history.estimate_tokens(mix) - 20000)
sz = sizes_of(m)
cut = [i for i in range(12) if sz[i] < 400]
check('all big outputs are stubbed before any small one', cut == [0, 1, 2, 4, 6, 8], (cut, sz))
m = history.stub_old_outputs(mix, 2, (), 8000, never)
sz = sizes_of(m)
check('then the small ones, but the newest result stays', all(x < 400 for x in sz[:-1]) and sz[-1] > 900, sz)

m = history.stub_old_outputs(named(convo(8, image_every=100, out_len=20000), 2, 'decide_answers'), 2, ('decide_answers',), 8000, never)
check('the newest decide_answers result is never cut', sizes_of(m)[1] > 19000 and sizes_of(m)[0] < 400 and sizes_of(m)[-1] > 19000, sizes_of(m))
m = history.stub_old_outputs(named(named(convo(8, image_every=100, out_len=20000), 2, 'decide_answers'), 5, 'decide_answers'), 2, ('decide_answers',), 8000, never)
check('an older decide_answers result is cut once a newer one exists', sizes_of(m)[1] < 400 and sizes_of(m)[4] > 19000, sizes_of(m))
m = history.stub_old_outputs(convo(8, image_every=100, out_len=20000), 6, (), 8000, 21000)
sz = sizes_of(m)
check('recent outputs are cut oldest first when the old ones are not enough', all(x < 400 for x in sz[:4]) and all(x > 19000 for x in sz[4:]), sz)

# processor thresholds: stub at 50% of the window, down to 35%; the overhead counts against them
conv = convo(30, image_every=100, out_len=4000)  # about 30k tokens
check('a history under the stub mark is not touched', sizes_of(history.make_processor(window=100000)(conv)) == sizes_of(conv))
check('a history over the stub mark is stubbed', sum(x < 400 for x in sizes_of(history.make_processor(window=50000)(conv))) > 10)
check('the overhead moves the mark', sum(x < 400 for x in sizes_of(history.make_processor(window=100000, overhead_tokens=30000)(conv))) > 5)
p50 = history.make_processor(window=50000)(conv)
check('stubbing leaves room: it ends near the stub target, not at the mark', history.estimate_tokens(p50) < 0.4 * 50000, history.estimate_tokens(p50))
trig, tgt, summ = history.limits(20000, 12000, 0.5, 0.35, 0.75)
check('a large overhead on a small window still leaves the history room, in order', tgt >= 0.15 * 20000 and tgt < trig < summ, (trig, tgt, summ))
trig, tgt, summ = history.limits(200000, 12000, 0.5, 0.35, 0.75)
check('limits: the marks are fractions of the window minus the overhead', (trig, tgt, summ) == (88000, 58000, 138000), (trig, tgt, summ))

big = convo(40, image_every=100, out_len=2000)
s = history.summarize_old(big, target_tokens=2000, keep_tail=10)
check('summary shrinks the history', history.estimate_tokens(s) < history.estimate_tokens(big) and len(s) < len(big))
check('the task stays first, and the summary is with it', isinstance(s[0], ModelRequest) and s[0].parts[0].content == 'task'
      and any(history.SUMMARY_MARK in str(p.content) for p in s[0].parts[1:]), s[0].parts)
check('tail starts with a model response (calls keep their results)', isinstance(s[1], ModelResponse))


def paired(msgs):
    calls = {p.tool_call_id for x in msgs for p in x.parts if isinstance(p, ToolCallPart)}
    rets = {p.tool_call_id for x in msgs for p in x.parts if isinstance(p, ToolReturnPart)}
    return calls == rets


check('every kept call has its result and the other way round', paired(s))
s2 = history.summarize_old(big, 2000, 10)
s3 = history.summarize_old(s2, 500, 10)
check('a second summary replaces the first, keeping its lines', sum(history.SUMMARY_MARK in str(p.content) for p in s3[0].parts) == 1 and '- shell(step 0)' in str(s3[0].parts[-1].content), s3[0].parts[-1].content[:300])
da = named(convo(40, image_every=100, out_len=2000), 3, 'decide_answers')
s2 = history.summarize_old(da, 2000, 10, ('decide_answers',))
kept = [p.tool_call_id for x in s2 for p in x.parts if isinstance(p, ToolCallPart) and p.tool_name == 'decide_answers']
check('a summary keeps the newest decide_answers call with its result', kept == ['c3'] and paired(s2), kept)
check('and summarizes the rest of the old steps instead of keeping everything after the call', len(s2) < 20 and 'step 4' in str(s2[0].parts[-1].content), len(s2))
fat = convo(14, image_every=100, out_len=40000)  # the newest steps alone are over the target
s4 = history.summarize_old(fat, 20000, 12)
check('a summary keeps cutting (fewer kept messages) until it fits or nothing is left to cut', len(s4) < 12 and isinstance(s4[1], ModelResponse), len(s4))
big_run = convo(60, image_every=100, out_len=20000)
out = history.make_processor(window=100000)(big_run)
check('processor: stubs, then summarizes; the task is first', history.estimate_tokens(out) <= 75000 and out[0].parts[0].content == 'task' and paired(out), history.estimate_tokens(out))
three = convo(3)
check('small histories are untouched', history.summarize_old(three, 100000, 4) is three)

# prompt cache: fed one step at a time, a request rarely changes the messages the model has already seen
proc = history.make_processor(window=200000, overhead_tokens=9000)
stored = [ModelRequest(parts=[UserPromptPart(content='task')])]
changed = summaries = 0
for i in range(150):
    stored.append(ModelResponse(parts=[ToolCallPart('shell', {'cmd': 'x'}, tool_call_id='c%d' % i)]))
    stored.append(ModelRequest(parts=[ToolReturnPart(tool_name='shell', content='y' * (12000 if i % 3 == 0 else 2500), tool_call_id='c%d' % i)]))
    before = stored[:-2]
    stored = proc(stored)
    changed += stored[:len(before)] != before
    summaries += len(stored) < len(before) + 2
check('over 150 steps fewer than 10%% of the requests change what was sent before (%d did, %d summaries)' % (changed, summaries), changed < 15, changed)
check('and the history stays inside the window', history.estimate_tokens(stored) + 9000 < 0.75 * 200000, history.estimate_tokens(stored))

seen = []


def model(messages, info):
    seen.append(messages)
    n = sum(isinstance(x, ModelResponse) for x in messages)
    if n < 12:
        return ModelResponse(parts=[ToolCallPart('shot', {})])
    return ModelResponse(parts=[TextPart('done')])


import agents  # noqa: E402
agent = Agent(FunctionModel(model), **agents.history_kwargs('screener'))


@agent.tool_plain
def shot():
    return ToolReturn(return_value='picture attached', content=[BinaryContent(data=b'x' * 100, media_type='image/png')])


out = agent.run_sync('go').output
check('agent runs through the processor', out == 'done')
check('the model never saw more than 3 images', max(images(m) for m in seen) <= 3, [images(m) for m in seen])
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
