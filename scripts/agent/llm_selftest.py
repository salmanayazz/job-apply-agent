#!/usr/bin/env python3
"""Self-test for llm.py: provider models, the effort mapping and probe(), with fake models. No network."""
import os
import sys
import tempfile
tmp = tempfile.mkdtemp(prefix='llm_test_')
os.environ['JOB_APPS_DATA_DIR'] = tmp + '/data'
os.environ['JOB_APPS_SECRETS_DIR'] = tmp + '/keys'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import llm  # noqa: E402
import llm_settings as s  # noqa: E402
try:
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, UserPromptPart, ToolReturnPart  # noqa: E402
    from pydantic_ai.models.function import FunctionModel  # noqa: E402
except ImportError:
    print('SKIP pydantic-ai is not installed')
    sys.exit(0)

res = []


def check(name, ok, detail=''):
    res.append(bool(ok))
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else ' :: ' + str(detail)))


check('effort is passed through', llm.thinking_for('anthropic', 'high') == 'high' and llm.thinking_for('openai', 'xhigh') == 'xhigh'
      and llm.thinking_for('openai-compatible', 'minimal') == 'minimal')
check('off turns thinking off', llm.thinking_for('gemini', 'off') is False)
check('off leaves it out for compatible endpoints', llm.thinking_for('openai-compatible', 'off') is None
      and llm.settings_for('openai-compatible', 'off') == {})
check('each provider gets an effort it accepts: compatible endpoints low, medium or high, mapped to the nearest',
      [s.accepted_effort('openai-compatible', e) for e in s.EFFORTS] == ['off', 'low', 'low', 'medium', 'high', 'high', 'high']
      and s.accepted_effort('anthropic', 'max') == 'max')
check('compatible effort goes in openai_reasoning_effort', llm.settings_for('openai-compatible', 'xhigh') == {'openai_reasoning_effort': 'high'}
      and llm.settings_for('openai-compatible', 'minimal') == {'openai_reasoning_effort': 'low'} and llm.settings_for('anthropic', 'low') == {'thinking': 'low'})
for prov, url, cls in (('anthropic', '', 'AnthropicModel'), ('openai', '', 'OpenAIChatModel'), ('gemini', '', 'GoogleModel'),
                       ('openai-compatible', 'http://localhost:8000/v1', 'OpenAIChatModel')):
    s.set_provider(provider=prov, base_url=url)
    s.set_role('tailor', model='m', effort='low')
    s.set_key('dummy-key')
    try:
        m, st = llm.model_for('tailor')
        want = {'openai_reasoning_effort': 'low'} if prov == 'openai-compatible' else {'thinking': 'low'}
        check('model for ' + prov, type(m).__name__ == cls and st == want,
              (type(m).__name__, st))
    except Exception as e:
        check('model for ' + prov, False, e)


def wire_body(provider, base, name, effort):
    """The JSON body the model sends over HTTP (a mock transport answers; no network)."""
    import json
    import importlib
    import openai
    # the httpx module the OpenAI SDK itself uses (its name differs between SDK versions)
    httpx = importlib.import_module(next(c.__module__ for c in openai.DefaultAsyncHttpxClient.__mro__ if c.__module__.split('.')[0].startswith('httpx')).split('.')[0])
    from openai import AsyncOpenAI
    from pydantic_ai import Agent
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={'id': 'x', 'object': 'chat.completion', 'created': 0, 'model': name, 'choices': [
            {'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'hi'}}],
            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}})
    client = AsyncOpenAI(base_url=base, api_key='k', http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    m = OpenAIChatModel(name, provider=OpenAIProvider(openai_client=client))
    Agent(m, model_settings=llm.settings_for(provider, effort) or None).run_sync('hello')
    return bodies[0]


try:
    for eff, want in (('high', 'high'), ('xhigh', 'high'), ('minimal', 'low')):
        b = wire_body('openai-compatible', 'http://proxy.test/v1', 'claude-sonnet-5-5', eff)
        check('claude model behind a gateway sends reasoning_effort ' + want + ' for ' + eff, b.get('reasoning_effort') == want, b)
    b = wire_body('openai-compatible', 'http://proxy.test/v1', 'claude-sonnet-5-5', 'off')
    check('off sends no reasoning_effort to a gateway', 'reasoning_effort' not in b, b)
    b = wire_body('openai', 'http://proxy.test/v1', 'claude-sonnet-5-5', 'high')  # the unified `thinking` setting: dropped for this name
    check('the unified thinking setting is dropped for a claude name (why settings_for exists)', 'reasoning_effort' not in b, b)
except Exception as e:
    check('wire test', False, '%s: %s' % (type(e).__name__, e))

s.set_provider(provider='openai-compatible', base_url='')
try:
    llm.model_for('tailor')
    check('compatible needs base_url', False)
except s.Err:
    check('compatible needs base_url', True)
s.set_provider(provider='anthropic')
s.set_role('tailor', model='')
try:
    llm.model_for('tailor')
    check('model name needed', False)
except s.Err:
    check('model name needed', True)


def good(messages, info):
    last = messages[-1]
    if any(isinstance(p, UserPromptPart) and isinstance(p.content, list) for p in last.parts):
        return ModelResponse(parts=[TextPart('red')])  # the picture arrived in a user message
    if any(isinstance(p, ToolReturnPart) for p in last.parts):
        return ModelResponse(parts=[TextPart('7319')])
    if any(t.name == 'show_square' for t in info.function_tools):
        return ModelResponse(parts=[ToolCallPart('show_square', {})])
    return ModelResponse(parts=[ToolCallPart('secret_number', {})])


r = llm.probe('tailor', model=FunctionModel(good))
check('probe passes with a capable model', r['tool_calling'] and r['image_input'] and not r['error'], r)


def broken(messages, info):
    raise RuntimeError('endpoint does not accept images')


r = llm.probe('tailor', model=FunctionModel(broken))
check('probe reports failures', not r['tool_calling'] and not r['image_input'] and 'RuntimeError' in r['error'], r)
png = llm._png()
check('png is valid', png[:8] == b'\x89PNG\r\n\x1a\n' and png.endswith(b'IEND\xaeB`\x82'))

# ---- list_models against a local stub server ----
import json  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402
from urllib.parse import urlsplit, parse_qs  # noqa: E402
seen = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        seen.append((u.path, dict(self.headers), q))
        if u.path == '/bad/models':
            return self.reply(401, {'error': 'bad key SECRETKEY'})  # an endpoint that echoes the key
        if u.path == '/v1/models' and 'x-api-key' in self.headers:
            if q.get('after_id'):
                return self.reply(200, {'data': [{'id': 'claude-b'}], 'has_more': False, 'last_id': 'claude-b'})
            return self.reply(200, {'data': [{'id': 'claude-z'}, {'id': 'claude-a'}], 'has_more': True, 'last_id': 'claude-a'})
        if u.path.endswith('/models') and u.path.startswith('/gem'):
            if q.get('pageToken'):
                return self.reply(200, {'models': [{'name': 'models/gemini-b'}]})
            return self.reply(200, {'models': [{'name': 'models/gemini-z'}], 'nextPageToken': 'p2'})
        if u.path == '/v1/models':
            return self.reply(200, {'data': [{'id': 'gpt-b'}, {'id': 'gpt-a'}]})
        self.reply(404, {})


srv = HTTPServer(('127.0.0.1', 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = 'http://127.0.0.1:%d' % srv.server_port
s.set_key('SECRETKEY')
s.set_provider(provider='openai-compatible', base_url=base + '/v1/')
r = llm.list_models()
check('openai-style listing, sorted, trailing slash stripped', r == {'ok': True, 'models': ['gpt-a', 'gpt-b'], 'error': ''}, r)
check('openai-style sends a bearer key', seen[-1][1].get('Authorization') == 'Bearer SECRETKEY', seen[-1])
s.set_provider(provider='anthropic', base_url=base)
r = llm.list_models()
check('anthropic-style listing follows paging', r['ok'] and r['models'] == ['claude-a', 'claude-b', 'claude-z'], r)
check('anthropic-style sends x-api-key and version', any({k.lower(): v for k, v in h.items()}.get('x-api-key') == 'SECRETKEY' and {k.lower(): v for k, v in h.items()}.get('anthropic-version') == '2023-06-01'
                                                           for _, h, _ in seen), seen)
s.set_provider(provider='gemini', base_url=base + '/gem')
r = llm.list_models()
check('gemini listing strips models/ and pages', r['ok'] and r['models'] == ['gemini-b', 'gemini-z'], r)
s.set_provider(provider='openai-compatible', base_url=base + '/bad')
r = llm.list_models()
check('an error is short and never holds the key', not r['ok'] and r['models'] == [] and '401' in r['error'] and 'SECRETKEY' not in r['error'], r)
s.set_provider(provider='openai-compatible', base_url='http://127.0.0.1:1')
r = llm.list_models()
check('an unreachable endpoint is an error', not r['ok'] and r['error'] and 'SECRETKEY' not in r['error'], r)
s.set_provider(provider='openai-compatible', base_url='')
check('compatible without base_url is an error', not llm.list_models()['ok'])
s.set_provider(provider='openai-compatible', base_url=base + '/v1')
s.set_role('screener', model='m1')
s.set_role('tailor', model='m1')
s.set_role('applicant', model='m2')
calls = []
t = llm.test_endpoint(lambda n: calls.append(n) or {'tool_calling': True, 'image_input': n != 'applicant', 'error': ''})
check('test_endpoint probes each distinct model once', len(calls) == 2 and set(t['roles']) == {'screener', 'tailor', 'applicant', 'navigator', 'scout', 'decider', 'filler'}
      and t['endpoint'] == {'ok': True, 'models_count': 2, 'error': ''} and t['roles']['tailor']['model'] == 'm1'
      and not t['roles']['applicant']['image_input'] and t['roles']['decider']['model'] == 'm2', (calls, t))
s.set_role('tailor', model='')
check('roles without a model are skipped', 'tailor' not in llm.test_endpoint(lambda n: {'tool_calling': True, 'image_input': True, 'error': ''})['roles'])
s.set_retry(model='m3')
calls.clear()
t = llm.test_endpoint(lambda n, v='': calls.append((n, v)) or {'tool_calling': True, 'image_input': True, 'error': ''})
check('test_endpoint probes the retry model as its own entry', t['roles']['applicant retry']['model'] == 'm3' and ('applicant', 'retry') in calls
      and 'applicant' in t['roles'], (calls, t))
s.set_retry(model='m2')  # the same model as the applicant: probed once
calls.clear()
llm.test_endpoint(lambda n, v='': calls.append((n, v)) or {'tool_calling': True, 'image_input': True, 'error': ''})
check('a retry model shared with a role is probed once', len(calls) == 2 and ('applicant', 'retry') not in calls, calls)
s.set_retry(model='')
check('no retry model, no retry entry', 'applicant retry' not in llm.test_endpoint(lambda n, v='': {'tool_calling': True, 'image_input': True, 'error': ''})['roles'])
s.set_retry(model='m3', effort='high')
check('model_for takes the retry variant', llm.model_for('applicant', 'retry')[0].model_name == 'm3' and llm.model_for('applicant')[0].model_name == 'm2'
      and llm.model_for('applicant', 'retry')[1] == llm.settings_for(s.provider()['provider'], 'high'), llm.model_for('applicant', 'retry'))
print('SUMMARY %d/%d' % (sum(res), len(res)))
sys.exit(0 if all(res) else 1)
