#!/usr/bin/env python3
"""Run logs of the three agents (screener, tailor, applicant), so the owner can see what each LLM is doing. Standard library only.

Each run_role() call writes one JSON-lines transcript, one event per line, as the run goes:
  <run logs>/agent_logs/<role>/<UTC start>_<listing slug>.jsonl
  start {role, model, listing, url_key, task}, model_text {text}, tool_call {name, args}, tool_result {name, text},
  end {ok, output | error, requests, tool_calls, seconds}; every event has t (UTC time).
<run logs>/agent_logs/<role>/current.json says whether the role is running now. <run logs>/agent_logs/pipeline.log holds the
service's own lines. Secrets are scrubbed from the log only; the model sees everything unchanged.

  agent_log.py status | runs ROLE | show ROLE [ID] [--follow] | pipeline [N]
"""
import json
import os
import re
import sys
import threading
import time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import jsonfile  # noqa: E402

ROLES = ('screener', 'tailor', 'applicant')  # the run logs the UI lists (the tailor's older logs; it now logs inside the applicant's)
HELPER_ROLES = ('navigator', 'scout', 'decider', 'filler')  # logged inside the applicant's run; their own logs only from selftests
KEEP = 300                 # newest logs kept per role
STALE_SECONDS = 20 * 60    # a running log not written for this long means the process died
TRIM = 2000                # characters kept per text field
PIPELINE_MAX = 2 * 1024 * 1024
ID_RX = re.compile(r'^\d{8}T\d{6}Z_[a-z0-9-]{0,60}$')
BATCH = 2000               # most events one read returns
_lock = threading.Lock()


def root():
    return os.path.join(config.RUN_LOGS, 'agent_logs')


def role_dir(role):
    if role not in ROLES + HELPER_ROLES:
        raise ValueError('unknown role: %r' % (role,))
    return os.path.join(root(), role)


def log_path(role, log_id):
    """The file of a log id (role/id from the UI or the CLI); ValueError for anything that is not an id."""
    if not ID_RX.match(log_id or ''):
        raise ValueError('bad log id: %r' % (log_id,))
    return os.path.join(role_dir(role), log_id + '.jsonl')


# ---- scrubbing (log copy only) ----------------------------------------------------------------------------------

WEBHOOK_RX = re.compile(r'https?://(?:[\w-]+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\S+', re.I)
URL_RX = re.compile(r'https?://[^\s"\'<>]+')
CODE_KEY_RX = re.compile(r'("code"\s*:\s*)("[^"]*"|[^,}\s]+)')
DIGITS_RX = re.compile(r'(?<![\w.])\d{4,10}(?![\w.])')
VALUE_RX = re.compile(r'(--value[ =]+)("[^"]*"|\'[^\']*\'|\S+)')
SECRET_LABEL_RX = re.compile(r'--label[ =]+["\']?[^"\'|;&]*(pass|secret|code|token)', re.I)


def scrub(text, one_time=False):
    """Text with every known secret (guard.py), webhook URLs and (one_time: output of a mail-code command) codes and
    links removed."""
    text = str(text)
    try:
        import guard
        text = guard.scrub(text)
    except Exception:
        pass
    try:
        import llm_settings
        key = llm_settings.key_value()
    except Exception:
        key = ''
    if len(key) >= 8:
        text = text.replace(key, '[redacted]')
    text = WEBHOOK_RX.sub('[redacted]', text)
    if one_time:
        text = DIGITS_RX.sub('[redacted]', CODE_KEY_RX.sub(r'\1"[redacted]"', URL_RX.sub('[redacted]', text)))
    return text


def scrub_cmd(cmd):
    """A shell command with the value typed into a password-like field removed."""
    cmd = scrub(cmd)
    return VALUE_RX.sub(r'\1[redacted]', cmd) if SECRET_LABEL_RX.search(cmd) else cmd


def trim(text, limit=TRIM):
    text = str(text)
    return text if len(text) <= limit else '%s ... [%d characters cut]' % (text[:limit], len(text) - limit)


def _text(content):
    """A tool result as text; an image (or other binary) is '[image]'."""
    if isinstance(content, str):
        return content
    if getattr(content, 'media_type', None) and hasattr(content, 'data'):
        return '[image]'
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(content)


# ---- one run -----------------------------------------------------------------------------------------------------

def _field(task, label):
    m = re.search(r'^%s: (.*)$' % re.escape(label), task or '', re.M)
    return m.group(1).strip() if m else ''


def listing_of(task):
    """('Company - Role', url key) from a task made by agents.listing_task; empty strings when the task names no listing."""
    company, title = _field(task, 'Company'), _field(task, 'Role')
    return ' - '.join(x for x in (company, title) if x), _field(task, 'URL key')


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', (text or '').lower()).strip('-')[:40]


def _compact(t=None):
    return time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(t))


def prune(role, keep=KEEP):
    names = sorted(n for n in os.listdir(role_dir(role)) if n.endswith('.jsonl')) if os.path.isdir(role_dir(role)) else []
    for n in names[:max(0, len(names) - keep)]:
        try:
            os.remove(os.path.join(role_dir(role), n))
        except OSError:
            pass


class RunLog:
    """The log of one run. Every method is safe to call: a failure to write never stops the agent."""

    def __init__(self, role, task, model=''):
        self.role, self.t0 = role, time.time()
        self.listing, self.url_key = listing_of(task)
        self.calls = {}  # tool call id -> (name, one_time) for scrubbing results
        d = role_dir(role)
        try:
            os.makedirs(d, exist_ok=True)
            prune(role, KEEP - 1)
            base = '%s_%s' % (_compact(self.t0), slug(self.listing) or slug(task.split('\n')[0]) or 'task')
            self.id, n = base, 1
            while os.path.exists(os.path.join(d, self.id + '.jsonl')):
                n += 1
                self.id = '%s-%d' % (base, n)
        except OSError:
            self.id = ''
        self.path = os.path.join(d, self.id + '.jsonl') if self.id else ''
        self.ref = '%s/%s' % (role, self.id) if self.id else ''
        self.event('start', role=role, model=str(model), listing=self.listing, url_key=self.url_key, task=trim(scrub(task)))
        self._status({'running': True, 'since': jsonfile.utc_now(), 'listing': self.listing, 'log': self.id})

    def _status(self, d):
        try:
            jsonfile.write_json_atomic(os.path.join(role_dir(self.role), 'current.json'), d)
        except OSError:
            pass

    def event(self, kind, **fields):
        if not self.path:
            return
        try:
            jsonfile.append_jsonl(self.path, dict(t=jsonfile.utc_now(), kind=kind, **fields))
        except OSError:
            pass

    def node(self, node, agent=''):
        """Log what a graph node of a Pydantic AI run holds: the model's text and tool calls, or the tool results.
        agent: the helper that ran it (navigator, tailor, scout, decider, filler); its events are tagged [agent] in the
        same transcript."""
        tag = '[%s] ' % agent if agent else ''
        try:
            parts = getattr(getattr(node, 'model_response', None), 'parts', None)
            for p in parts or ():
                kind = type(p).__name__
                if kind == 'TextPart' and p.content.strip():
                    self.event('model_text', text=tag + trim(scrub(p.content)))
                elif kind == 'ToolCallPart':
                    args = p.args_as_dict()
                    one_time = p.tool_name == 'email_code'
                    self.calls[p.tool_call_id] = (p.tool_name, one_time)
                    self.event('tool_call', name=tag + p.tool_name,
                               args={k: trim(scrub_cmd(v) if isinstance(v, str) else scrub(_text(v))) for k, v in args.items()})
            request = getattr(node, 'request', None)
            image = False
            for p in getattr(request, 'parts', None) or ():
                kind = type(p).__name__
                if kind in ('ToolReturnPart', 'RetryPromptPart'):
                    name, one_time = self.calls.get(p.tool_call_id, (p.tool_name, False))
                    text = _text(p.content) if kind == 'ToolReturnPart' else 'retry: ' + _text(p.content)
                    self.event('tool_result', name=tag + (name or ''), text=trim(scrub(text, one_time)))
                elif kind == 'UserPromptPart' and not isinstance(p.content, str):
                    image = image or any(not isinstance(c, str) for c in p.content)
            if image:
                self.event('tool_result', name=tag + 'image', text='[image]')
        except Exception as e:  # the log must never break a run
            self.event('log_error', text=trim('%s: %s' % (type(e).__name__, e)))

    def end(self, result):
        """Close the log with a agents.Result (output, error, counts)."""
        out = result.output
        body = {'ok': out is not None, 'requests': result.requests, 'tool_calls': result.tool_calls,
                'seconds': round(result.seconds, 1)}
        if out is not None:
            body['output'] = json.loads(json.dumps(out.model_dump() if hasattr(out, 'model_dump') else out, default=str))
        else:
            body['error'] = trim(scrub(result.error))
        self.event('end', **body)
        self._status({'running': False, 'last_end': jsonfile.utc_now(), 'last_ok': body['ok'], 'listing': self.listing, 'log': self.id})


# ---- reading (the UI and the CLI) --------------------------------------------------------------------------------

def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def _parse_utc(s):
    try:
        import calendar
        return calendar.timegm(time.strptime(s, '%Y-%m-%dT%H:%M:%SZ'))
    except (TypeError, ValueError):
        return 0


def role_status(role, now=None):
    """{status: running|idle|stale, since, listing, elapsed, log, last_end, last_ok} for a role."""
    now = now or time.time()
    cur = jsonfile.read_json(os.path.join(role_dir(role), 'current.json'), {}) or {}
    out = {'status': 'idle', 'since': cur.get('since'), 'listing': cur.get('listing', ''), 'elapsed': None, 'log': cur.get('log', ''),
           'last_end': cur.get('last_end'), 'last_ok': cur.get('last_ok')}
    if cur.get('running'):
        quiet = now - (_mtime(log_path(role, cur['log'])) if ID_RX.match(cur.get('log') or '') else 0)
        out['status'] = 'stale' if quiet > STALE_SECONDS else 'running'
        out['elapsed'] = int(now - _parse_utc(cur.get('since')))
    return out


def _last_line(path):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 16384))
            lines = f.read().decode('utf-8', 'ignore').splitlines()
        return json.loads(lines[-1]) if lines else {}
    except (OSError, ValueError, IndexError):
        return {}


def summary(role, log_id, running=''):
    """One run in a list: id, start, listing, model, state (ok, error, running, unfinished), seconds."""
    path = log_path(role, log_id)
    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            first = json.loads(f.readline() or '{}')
    except (OSError, ValueError):
        first = {}
    last = _last_line(path)
    done = last.get('kind') == 'end'
    state = ('ok' if last.get('ok') else 'error') if done else ('running' if log_id == running else 'unfinished')
    return {'id': log_id, 'start': first.get('t'), 'listing': first.get('listing', ''), 'model': first.get('model', ''), 'state': state,
            'seconds': last.get('seconds') if done else None, 'error': last.get('error', '') if done else '',
            'result': _result_text(last) if done else ''}


def _result_text(end):
    o = end.get('output') or {}
    return str(o.get('decision') or o.get('result') or o.get('status') or '')


def runs(role, limit=50):
    """The newest runs of a role, newest first."""
    try:
        names = sorted((n[:-6] for n in os.listdir(role_dir(role)) if n.endswith('.jsonl')), reverse=True)[:limit]
    except OSError:
        return []
    st = role_status(role)
    running = st['log'] if st['status'] == 'running' else ''
    return [summary(role, n, running) for n in names]


def overview(limit=50):
    """Every role's status, its last run and its recent runs."""
    out = {}
    for r in ROLES:
        st = role_status(r)
        lst = runs(r, limit)
        done = [x for x in lst if x['state'] in ('ok', 'error')]
        out[r] = dict(st, last=done[0] if done else None, runs=lst)
    return {'roles': out, 'running': any(v['status'] == 'running' for v in out.values())}


def events(role, log_id, after=0):
    """{events, next, done}: the events after line `after` (complete lines only), for incremental polling."""
    path = log_path(role, log_id)
    out, n = [], 0
    try:
        with open(path, 'rb') as f:
            for raw in f:
                if not raw.endswith(b'\n'):
                    break  # still being written
                n += 1
                if n > after and len(out) < BATCH:
                    try:
                        out.append(json.loads(raw))
                    except ValueError:
                        out.append({'kind': 'log_error', 'text': 'unreadable line'})
                elif n > after:
                    n -= 1
                    break
    except OSError:
        raise FileNotFoundError('no such log: %s/%s' % (role, log_id))
    return {'events': out, 'next': max(after, n), 'done': bool(out and out[-1].get('kind') == 'end') or _last_line(path).get('kind') == 'end'}


# ---- the pipeline service's own log -----------------------------------------------------------------------------

def pipeline_log_path():
    return os.path.join(root(), 'pipeline.log')


def append_pipeline(line):
    """Add a line to pipeline.log; at about 2 MB the file moves to pipeline.log.1 (one old file is kept)."""
    p = pipeline_log_path()
    try:
        with _lock:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.exists(p) and os.path.getsize(p) > PIPELINE_MAX:
                os.replace(p, p + '.1')
            with open(p, 'a', encoding='utf-8') as f:
                f.write(scrub(line) + '\n')
    except OSError:
        pass


def pipeline_tail(lines=200):
    """The last `lines` lines of pipeline.log."""
    lines = max(1, min(int(lines), 5000))
    try:
        with open(pipeline_log_path(), 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - lines * 400))
            return f.read().decode('utf-8', 'ignore').splitlines()[-lines:]
    except OSError:
        return []


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    p = sub.add_parser('runs'); p.add_argument('role', choices=ROLES)
    p = sub.add_parser('show'); p.add_argument('role', choices=ROLES); p.add_argument('id', nargs='?')
    p.add_argument('--follow', action='store_true')
    p = sub.add_parser('pipeline'); p.add_argument('lines', nargs='?', type=int, default=50)
    a = ap.parse_args(argv)
    if a.cmd == 'status':
        print(json.dumps(overview(), indent=1))
    elif a.cmd == 'runs':
        print(json.dumps(runs(a.role), indent=1))
    elif a.cmd == 'show':
        follow(a.role, a.id, a.follow)
    else:
        print('\n'.join(pipeline_tail(a.lines)))


def format_event(e):
    k = e.get('kind')
    if k == 'tool_call':
        return '%s CALL %s %s' % (e['t'], e.get('name'), json.dumps(e.get('args'), ensure_ascii=False))
    if k == 'tool_result':
        return '%s RESULT %s: %s' % (e['t'], e.get('name'), e.get('text'))
    if k == 'model_text':
        return '%s SAYS %s' % (e['t'], e.get('text'))
    return '%s %s %s' % (e.get('t'), (k or '?').upper(), json.dumps({x: v for x, v in e.items() if x not in ('t', 'kind')}, ensure_ascii=False))


def follow(role, log_id=None, keep_going=False):
    """Print a log (the newest when no id); with keep_going, wait for more until the run ends."""
    log_id = log_id or (runs(role, 1) or [{}])[0].get('id')
    if not log_id:
        print('no logs for %s' % role)
        return
    n = 0
    while True:
        r = events(role, log_id, n)
        for e in r['events']:
            print(format_event(e), flush=True)
        n = r['next']
        if not keep_going or r['done']:
            return
        time.sleep(2)


if __name__ == '__main__':
    main(sys.argv[1:])
