#!/usr/bin/env python3
"""Build the Pydantic AI model for a pipeline role, and test what an endpoint supports.

  llm.py probe ROLE     one tool call and one image against the role's model (ROLE 'retry': the applicant's retry model); prints JSON
                        {"role", "model", "tool_calling", "image_input", "error"} (exit 0 when both work)
  llm.py models         the model ids the provider offers; prints JSON {"ok", "models", "error"} (standard library only)
  llm.py test           list the models, then probe each distinct model the roles use; prints JSON
                        {"endpoint": {ok, models_count, error}, "roles": {name: {model, tool_calling, image_input, error}}}
  llm.py show ROLE     the shared provider (and whether its key is set, never the key) and the role's settings

model_for(role) reads data/llm_settings.json (llm_settings.py) and the key from llm_keys.env in the secrets folder. One
provider is shared by all roles; each role has its own model and effort. Providers:
anthropic, openai, gemini, and openai-compatible (any base_url: vLLM, Ollama, a gateway). The effort is passed to Pydantic
AI as its `thinking` setting, which it translates for each provider. Effort 'off' turns thinking off, except for
openai-compatible endpoints, where the setting is left out because some reject it. Pydantic AI only sends `thinking`
to model names it knows can reason, so for compatible endpoints the effort is sent directly as reasoning_effort
(low, medium or high; llm_settings.ACCEPTED_EFFORTS maps the others).
"""
import json
import os
import struct
import sys
import zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
config.use_venv()
os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')  # the startup banner would end up in the output of probe
os.environ.setdefault('PYDANTIC_AI_NO_VERSION_CHECK', '1')
import llm_settings  # noqa: E402

def thinking_for(provider, effort):
    """The `thinking` model setting for an effort, or None to leave the setting out."""
    if effort == 'off':
        return None if provider == 'openai-compatible' else False
    return effort


def settings_for(provider, effort):
    """The model settings that carry an effort to the provider."""
    if provider == 'openai-compatible':
        return {} if effort == 'off' else {'openai_reasoning_effort': llm_settings.accepted_effort(provider, effort)}
    t = thinking_for(provider, effort)
    return {} if t is None else {'thinking': t}


def build_model(pv, r):
    """The Pydantic AI model for the shared provider (llm_settings.provider) and a role's settings (llm_settings.role)."""
    key = llm_settings.key_value()
    p, name, url = pv['provider'], r['model'], pv['base_url'] or None
    if not name:
        raise llm_settings.Err('no model name set')
    if p == 'anthropic':
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
        return AnthropicModel(name, provider=AnthropicProvider(api_key=key or None, base_url=url))
    if p == 'gemini':
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider
        return GoogleModel(name, provider=GoogleProvider(api_key=key or None, base_url=url))
    if p in ('openai', 'openai-compatible'):
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider
        if p == 'openai-compatible' and not url:
            raise llm_settings.Err('openai-compatible needs a base_url')
        return OpenAIChatModel(name, provider=OpenAIProvider(base_url=url, api_key=key or ('none' if p == 'openai-compatible' else None)))
    raise llm_settings.Err('unknown provider %r' % p)


def model_for(role, variant=''):
    """(model, model_settings dict) for a role. variant 'retry' (applicant) gives the retry model."""
    pv, r = llm_settings.provider(), llm_settings.role(role, variant)
    return build_model(pv, r), settings_for(pv['provider'], r['effort'])


def _png(w=32, h=32, rgb=(255, 0, 0)):
    """A solid-colour PNG, built by hand so no imaging library is needed."""
    def chunk(tag, data):
        c = struct.pack('>I', len(data)) + tag + data
        return c + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


def probe(role, variant='', model=None, settings=None):
    """Test tool calling and image input of a role's model (or its retry variant). A model can be given (the selftests pass a fake).
    The image comes back from a tool, the way the applicant's screenshots do."""
    from pydantic_ai import Agent, BinaryContent, ToolReturn
    res = {'role': role, 'model': llm_settings.role(role, variant)['model'], 'tool_calling': False, 'image_input': False, 'error': ''}
    try:
        if model is None:
            model, settings = model_for(role, variant)
        agent = Agent(model, model_settings=settings or None, instructions='Answer in one short line.')

        @agent.tool_plain
        def secret_number() -> str:
            """Returns the secret number."""
            return '7319'
        out = agent.run_sync('Call the tool secret_number, then reply with the number it returned.').output
        res['tool_calling'] = '7319' in str(out)
    except Exception as e:
        res['error'] = ('tools: %s: %s' % (type(e).__name__, e))[:300]
    try:
        if model is None:
            model, settings = model_for(role, variant)
        agent = Agent(model, model_settings=settings or None, instructions='Answer in one short line.')

        @agent.tool_plain
        def show_square() -> ToolReturn:
            """Returns a picture of a coloured square."""
            return ToolReturn(return_value='picture attached', content=[BinaryContent(data=_png(), media_type='image/png')])
        out = agent.run_sync('Call the tool show_square, then reply with the colour of the square, one word.').output
        res['image_input'] = 'red' in str(out).lower()
    except Exception as e:
        res['error'] = (res['error'] + ' | ' if res['error'] else '') + ('image: %s: %s' % (type(e).__name__, e))[:300]
    return res


def _get_json(url, headers, key):
    """GET a JSON document. Errors raise OSError with a short message that never holds the key."""
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as r:
            return json.loads(r.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        detail = e.read(300).decode('utf-8', 'replace').strip().replace('\n', ' ')
        msg = 'HTTP %s %s' % (e.code, detail)
    except (OSError, ValueError) as e:
        msg = '%s: %s' % (type(e).__name__, getattr(e, 'reason', None) or e)
    raise OSError(msg.replace(key, '***') if key else msg)


def list_models():
    """The model ids the saved provider offers: {ok, models (sorted), error}. Standard library only; the error never holds the key."""
    pv, key = llm_settings.provider(), llm_settings.key_value()
    p, base = pv['provider'], (pv['base_url'] or '').rstrip('/')
    out = {'ok': False, 'models': [], 'error': ''}
    ids = set()
    try:
        if p in ('openai', 'openai-compatible'):
            if p == 'openai-compatible' and not base:
                raise OSError('openai-compatible needs a base_url')
            d = _get_json((base or 'https://api.openai.com/v1') + '/models', {'Authorization': 'Bearer ' + (key or 'none')}, key)
            ids.update(str(m['id']) for m in d.get('data') or [] if isinstance(m, dict) and m.get('id'))
        elif p == 'anthropic':
            if not key:
                raise OSError('no API key set')
            url, after = (base or 'https://api.anthropic.com') + '/v1/models?limit=1000', ''
            for _ in range(50):
                d = _get_json(url + (('&after_id=' + after) if after else ''), {'x-api-key': key, 'anthropic-version': '2023-06-01'}, key)
                ids.update(str(m['id']) for m in d.get('data') or [] if isinstance(m, dict) and m.get('id'))
                after = d.get('last_id') or ''
                if not (d.get('has_more') and after):
                    break
        elif p == 'gemini':
            if not key:
                raise OSError('no API key set')
            from urllib.parse import quote
            url, token = (base or 'https://generativelanguage.googleapis.com/v1beta') + '/models?pageSize=1000&key=' + quote(key), ''
            for _ in range(50):
                d = _get_json(url + (('&pageToken=' + quote(token)) if token else ''), {}, key)
                ids.update(str(m['name']).split('/', 1)[-1] if str(m['name']).startswith('models/') else str(m['name'])
                           for m in d.get('models') or [] if isinstance(m, dict) and m.get('name'))
                token = d.get('nextPageToken') or ''
                if not token:
                    break
        else:
            raise OSError('unknown provider %r' % p)
        out.update(ok=True, models=sorted(ids))
    except OSError as e:
        out['error'] = str(e).replace(key, '***')[:300] if key else str(e)[:300]
    return out


def test_endpoint(probe_fn=None):
    """Test the saved provider: list its models, then probe each distinct model the roles and the applicant's retry use.
    {endpoint: {ok, models_count, error}, roles: {name: {model, tool_calling, image_input, error}}}; the retry is 'applicant retry'."""
    probe_fn = probe_fn or probe
    lm = list_models()
    res = {'endpoint': {'ok': lm['ok'], 'models_count': len(lm['models']), 'error': lm['error']}, 'roles': {}}
    done = {}
    for n, role, variant in [(n, n, '') for n in llm_settings.ROLES] + [('applicant retry', 'applicant', 'retry')]:
        model = llm_settings.role(role, variant)['model']
        if not model:
            continue
        if model not in done:
            done[model] = probe_fn(role, variant) if variant else probe_fn(role)
        r = done[model]
        res['roles'][n] = {'model': model, 'tool_calling': r['tool_calling'], 'image_input': r['image_input'], 'error': r['error']}
    return res


def main(argv):
    if argv == ['models']:
        print(json.dumps(list_models()))
        return 0
    if argv == ['test']:
        r = test_endpoint()
        print(json.dumps(r))
        return 0 if r['endpoint']['ok'] and all(x['tool_calling'] and x['image_input'] for x in r['roles'].values()) else 1
    if len(argv) == 2 and argv[0] in ('probe', 'show') and argv[1] in (llm_settings.ROLES + (('retry',) if argv[0] == 'probe' else ())):
        if argv[0] == 'show':
            j = llm_settings.as_json()
            print(json.dumps({'provider': j['provider'], 'role': j['roles'][argv[1]]}, indent=1))
            return 0
        r = probe('applicant', 'retry') if argv[1] == 'retry' else probe(argv[1])
        print(json.dumps(r))
        return 0 if r['tool_calling'] and r['image_input'] else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
