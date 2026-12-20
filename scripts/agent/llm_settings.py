#!/usr/bin/env python3
"""Which LLM the pipeline uses, and the pipeline's own settings. Standard library only.

  llm_settings.py list                   the provider, every role and the pipeline settings, one line each (no key values)
  llm_settings.py get provider|ROLE|pipeline   one of them as JSON
  llm_settings.py set provider FIELD VALUE     change the shared provider (provider, base_url)
  llm_settings.py set ROLE FIELD VALUE   change a role field (model, effort)
  llm_settings.py set pipeline FIELD VALUE    change a pipeline setting (paused, digest_hour, timezone,
                                         preferences, context_tokens, poll.<source id>)
  llm_settings.py set retry FIELD VALUE  change the retry setting (model, effort, all)
  llm_settings.py set-key                read the API key from stdin and store it
  llm_settings.py json                   everything as JSON (what the review UI shows)

One provider (and one API key) serves every role. Roles: screener (decides whether a listing is worth applying to),
tailor (tailors the resume), applicant (the parent: eligibility, rulings, approves Submit) and its helpers navigator
(moves through the site), scout (lists a page's questions), decider (decides the answers) and filler (sets the answers
code could not); each has its own model and effort. An empty helper field means "same as the applicant" and follows it
when the applicant changes (a saved `answerer` role is read as the decider). The applicant also has a retry model and
effort (its helpers use them too): a listing that failed for a reason a stronger model could fix is tried once more with
them (an empty retry model turns retries off; `all` retries every FAILED, not only model-caused ones). Kept in
data/llm_settings.json (written atomically). The key lives in the secrets folder, in llm_keys.env, as LLM_API_KEY=... (mode
600) and falls back to the LLM_API_KEY environment variable; this file can store it and say whether it is set, and only
llm.py reads the value. With no key, the provider library uses its own standard variable (ANTHROPIC_API_KEY and so on).
"""
import datetime
import json
import os
import sys
import tempfile
import zoneinfo
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import jsonfile  # noqa: E402

DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
PATH = os.path.join(DATA, 'llm_settings.json')
KEYS_FILE = os.path.join(config.SECRETS_DIR, 'llm_keys.env')

HELPER_ROLES = ('navigator', 'scout', 'decider', 'filler')  # the applicant's helpers: an empty field follows the applicant
ROLES = ('screener', 'tailor', 'applicant') + HELPER_ROLES
OLD_NAMES = {'decider': 'answerer'}  # a role's name in older settings files
RETRY_ROLES = ('applicant',) + HELPER_ROLES
PROVIDERS = ('anthropic', 'openai', 'gemini', 'openai-compatible')
EFFORTS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
# The efforts a provider accepts (a provider not listed accepts all); another effort is sent as the nearest one.
ACCEPTED_EFFORTS = {'openai-compatible': ('low', 'medium', 'high')}


def accepted_effort(provider, effort):
    """The effort to send to a provider: the effort itself, or the nearest one it accepts."""
    ok = ACCEPTED_EFFORTS.get(provider)
    if effort == 'off' or not ok or effort in ok:
        return effort
    return min(ok, key=lambda e: abs(EFFORTS.index(e) - EFFORTS.index(effort)))

PROVIDER_FIELDS = ('provider', 'base_url')
ROLE_FIELDS = ('model', 'effort')
KEY_NAME = 'LLM_API_KEY'
DEFAULT_PROVIDER = {'provider': 'anthropic', 'base_url': ''}
DEFAULT_ROLE = {'model': '', 'effort': 'off'}
RETRY_FIELDS = ('model', 'effort', 'all')
DEFAULT_RETRY = {'model': '', 'effort': 'off', 'all': False}
DEFAULT_PIPELINE = {'preferences': '', 'poll': {}, 'paused': False, 'digest_hour': 23, 'timezone': '', 'context_tokens': 200000}
CONTEXT_TOKENS_RANGE = (20000, 1000000)
DEFAULT_POLL_MINUTES = 60


class Err(Exception):
    pass


def _saved():
    d = jsonfile.read_json(PATH, {})
    return d if isinstance(d, dict) else {}


def _write(d):
    jsonfile.write_json_atomic(PATH, d)


def provider():
    """The provider shared by all roles: {provider, base_url} (defaults filled in)."""
    return dict(DEFAULT_PROVIDER, **{k: v for k, v in (_saved().get('provider') or {}).items() if k in PROVIDER_FIELDS})


def retry():
    """The applicant's retry settings: {model, effort, all} (defaults filled in). An empty model means no retries."""
    return dict(DEFAULT_RETRY, **{k: v for k, v in (_saved().get('retry') or {}).items() if k in RETRY_FIELDS})


def role(name, variant=''):
    """One role's settings: {model, effort} (defaults filled in; the helpers' unset fields follow the applicant's).
    variant 'retry' (the applicant and its helpers) gives the retry model."""
    if name not in ROLES:
        raise Err('unknown role %r (known: %s)' % (name, ', '.join(ROLES)))
    if variant:
        if variant != 'retry' or name not in RETRY_ROLES:
            raise Err('only the applicant and its helpers have a retry variant')
        return {k: retry()[k] for k in ROLE_FIELDS}
    own = {k: v for k, v in saved_role(name).items() if k in ROLE_FIELDS}
    if name in HELPER_ROLES:
        return dict(role('applicant'), **{k: v for k, v in own.items() if v})
    return dict(DEFAULT_ROLE, **own)


def saved_role(name):
    """A role's saved fields (under its older name when the file predates it)."""
    roles = _saved().get('roles') or {}
    return dict(roles.get(name) or roles.get(OLD_NAMES.get(name, '')) or {})


def pipeline():
    """The pipeline settings (defaults filled in). poll maps a source id to minutes between reads."""
    p = dict(DEFAULT_PIPELINE, **(_saved().get('pipeline') or {}))
    p['poll'] = dict(p.get('poll') or {})
    p.pop('max_applications_per_day', None)  # the daily cap is gone; ignore it in older files
    return p


# ---- the owner's day: "today", its start and its run log follow the pipeline's timezone -------------------------------

def _zone(name):
    """The ZoneInfo for an IANA name (None for '': the system's local time). Err when the name is unknown."""
    if not name:
        return None
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise Err('unknown timezone %r (use an IANA name such as America/Vancouver; on Windows pip install tzdata)' % name)


def local_now():
    z = _zone(pipeline().get('timezone') or '')
    return datetime.datetime.now(z) if z else datetime.datetime.now().astimezone()


def today():
    """The local date, YYYY-MM-DD."""
    return local_now().strftime('%Y-%m-%d')


def day_start(day=None):
    """The UTC instant (aware datetime) at which a local day (YYYY-MM-DD, default today) begins."""
    d = datetime.datetime.strptime(day or today(), '%Y-%m-%d')
    z = _zone(pipeline().get('timezone') or '')
    return (d.replace(tzinfo=z) if z else d).astimezone(datetime.timezone.utc)


def run_name(day=None):
    """The run log name of a local day: its UTC start, e.g. 2026-12-13T08-00-00Z for midnight in Vancouver."""
    return day_start(day).strftime('%Y-%m-%dT%H-%M-%SZ')


def poll_minutes(sid):
    return max(1, int(pipeline()['poll'].get(sid) or DEFAULT_POLL_MINUTES))


def _check(field, value):
    value = str(value).strip()
    if field == 'provider' and value not in PROVIDERS:
        raise Err('provider must be one of %s' % ', '.join(PROVIDERS))
    if field == 'effort' and value not in EFFORTS:
        raise Err('effort must be one of %s' % ', '.join(EFFORTS))
    if field == 'base_url' and value and not value.startswith(('http://', 'https://')):
        raise Err('base_url must start with http:// or https://')
    return value


def _set_fields(section, key, allowed, fields):
    """Check and save fields under d[section] (or d[section][key] when key is given)."""
    d = _saved()
    cur = d.setdefault(section, {})
    if key:
        cur = cur.setdefault(key, {})
    for k, v in fields.items():
        if k not in allowed:
            raise Err('unknown %s field %r (known: %s)' % (section, k, ', '.join(allowed)))
        cur[k] = _check(k, v)
    _write(d)


def set_provider(**fields):
    _set_fields('provider', None, PROVIDER_FIELDS, fields)
    return provider()


def set_role(name, **fields):
    """Change a role's model or effort. A helper's empty value makes it follow the applicant again."""
    role(name)
    d = _saved()
    old = OLD_NAMES.get(name)
    if old and old in (d.get('roles') or {}):  # move the role's fields from its older name first (its own win)
        d['roles'][name] = dict(d['roles'].pop(old), **(d['roles'].get(name) or {}))
        _write(d)
    if name in HELPER_ROLES:
        follow = [k for k, v in fields.items() if k in ROLE_FIELDS and not str(v).strip()]
        _unset(name, follow)
        fields = {k: v for k, v in fields.items() if k not in follow}
    if fields:
        _set_fields('roles', name, ROLE_FIELDS, fields)
    return role(name)


def _bool(v):
    return v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes', 'on')


def _unset(name, fields):
    """Forget a role's saved fields, so they follow the default again."""
    d = _saved()
    cur = (d.get('roles') or {}).get(name) or {}
    if any(k in cur for k in fields):
        for k in fields:
            cur.pop(k, None)
        _write(d)


def set_retry(**fields):
    """model, effort and all (retry every FAILED, not only model-caused ones) of the applicant's retry."""
    d = _saved()
    cur = d.setdefault('retry', {})
    for k, v in fields.items():
        if k not in RETRY_FIELDS:
            raise Err('unknown retry field %r (known: %s)' % (k, ', '.join(RETRY_FIELDS)))
        cur[k] = _bool(v) if k == 'all' else _check(k, v)
    _write(d)
    return retry()


def _positive(field, v, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise Err('%s must be a whole number' % field)
    if not lo <= n <= hi:
        raise Err('%s must be between %d and %d' % (field, lo, hi))
    return n


def set_pipeline(**fields):
    """paused, digest_hour (local), timezone (IANA name, '' = the system's), preferences, poll (a dict of source id -> minutes),
    context_tokens (the applicant model's context window; history.py sizes the history and tools.py the shell output from it)."""
    d = _saved()
    p = dict(d.get('pipeline') or {})
    for k, v in fields.items():
        if k == 'paused':
            p[k] = _bool(v)
        elif k == 'digest_hour':
            p[k] = _positive(k, v, 0, 23)
        elif k == 'timezone':
            p[k] = str(v).strip()
            _zone(p[k])
        elif k == 'context_tokens':  # empty: the default
            if str(v).strip():
                p[k] = _positive(k, v, *CONTEXT_TOKENS_RANGE)
            else:
                p.pop(k, None)
        elif k == 'preferences':
            p[k] = str(v)
        elif k == 'poll':
            if not isinstance(v, dict):
                raise Err('poll must map source ids to minutes')
            p['poll'] = dict(p.get('poll') or {}, **{str(s): _positive('poll.' + str(s), m, 1, 10080) for s, m in v.items()})
        elif k.startswith('poll.'):
            p['poll'] = dict(p.get('poll') or {}, **{k[5:]: _positive(k, v, 1, 10080)})
        else:
            raise Err('unknown pipeline setting %r' % k)
    d['pipeline'] = p
    _write(d)
    return pipeline()


# ---- API keys ------------------------------------------------------------------------------------------------------

def _read_keys():
    out = {}
    try:
        for line in open(KEYS_FILE, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip().strip('"\'')
    except OSError:
        pass
    return out


def key_set():
    """True when the API key is stored (or in the environment). Never returns the value."""
    return bool(key_value())


def key_value():
    """The key itself, for llm.py to hand to the provider. Never print it."""
    return _read_keys().get(KEY_NAME) or os.environ.get(KEY_NAME) or ''


def set_key(value):
    value = (value or '').strip()
    if not value or '\n' in value:
        raise Err('the key must be a single non-empty line')
    keys = _read_keys()
    keys[KEY_NAME] = value
    os.makedirs(os.path.dirname(KEYS_FILE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(KEYS_FILE), prefix='.llm_keys.')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(''.join('%s=%s\n' % kv for kv in sorted(keys.items())))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, KEYS_FILE)
    return key_set()


def as_json():
    """Everything the UI shows. The provider carries key_set (true/false), never the key."""
    roles = {n: role(n) for n in ROLES}
    for n in HELPER_ROLES:  # as saved: an empty field means "same as the applicant"
        roles[n] = {k: saved_role(n).get(k) or '' for k in ROLE_FIELDS}
    return {'provider': dict(provider(), key_set=key_set()), 'roles': roles, 'retry': retry(), 'pipeline': pipeline(),
            'helper_roles': list(HELPER_ROLES), 'providers': list(PROVIDERS), 'efforts': list(EFFORTS), 'default_poll_minutes': DEFAULT_POLL_MINUTES}


def apply(body):
    """Apply a UI/CLI settings document: {provider: {provider, base_url, api_key}, roles: {name: {model, effort}},
    retry: {model, effort, all}, pipeline: {...}}. Unknown fields are ignored."""
    pv = dict(body.get('provider') or {})
    api_key = pv.pop('api_key', None)
    pv = {k: v for k, v in pv.items() if k in PROVIDER_FIELDS}
    if pv:
        set_provider(**pv)
    if api_key:
        set_key(api_key)
    for n, fields in (body.get('roles') or {}).items():  # a helper's empty field follows the applicant
        if n not in ROLES:  # a role this version does not have (an old page, an old file): ignored
            continue
        r = {k: v for k, v in dict(fields).items() if k in ROLE_FIELDS}
        if r:
            set_role(n, **r)
    rt = {k: v for k, v in dict(body.get('retry') or {}).items() if k in RETRY_FIELDS}
    if rt:
        set_retry(**rt)
    if body.get('pipeline'):
        set_pipeline(**body['pipeline'])
    return as_json()


def main(argv):
    cmd = argv[0] if argv else 'list'
    if cmd == 'list':
        j = as_json()
        pv = j['provider']
        print('provider\t%s\t%s\tkey %s' % (pv['provider'], pv['base_url'] or '-', 'set' if pv['key_set'] else 'NOT set'))
        for n in j['roles']:
            r = role(n)
            print('%s\t%s\teffort=%s%s' % (n, r['model'] or '-', r['effort'], ' (same as applicant)' if n in HELPER_ROLES and not any(j['roles'][n].values()) else ''))
        rt = j['retry']
        print('retry\t%s\teffort=%s\tall=%s' % (rt['model'] or '-', rt['effort'], rt['all']))
        p = j['pipeline']
        print('pipeline\tpaused=%s\tdigest_hour=%s\ttimezone=%s' % (p['paused'], p['digest_hour'], p['timezone'] or 'system'))
    elif cmd == 'json':
        print(json.dumps(as_json(), indent=1))
    elif cmd == 'get' and len(argv) == 2:
        j = as_json()
        one = dict(j['roles'], provider=j['provider'], retry=j['retry'], pipeline=j['pipeline'])
        if argv[1] not in one:
            raise Err('unknown name %r' % argv[1])
        print(json.dumps(one[argv[1]], indent=1))
    elif cmd == 'set' and len(argv) == 4:
        {'pipeline': set_pipeline, 'provider': set_provider, 'retry': set_retry}.get(argv[1], lambda **f: set_role(argv[1], **f))(**{argv[2]: argv[3]})
        print('ok')
    elif cmd == 'set-key' and len(argv) == 1:
        print('key: %s' % ('set' if set_key(sys.stdin.readline()) else 'NOT set'))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Err as e:
        print('error: %s' % e, file=sys.stderr)
        sys.exit(2)
