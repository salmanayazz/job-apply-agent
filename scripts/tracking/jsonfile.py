#!/usr/bin/env python3
"""Small helpers for the JSON and JSON-lines files in data/. Standard library only."""
import datetime
import json
import os
import tempfile


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def read_json(path, default=None):
    """The JSON in a file, or `default` when it is missing or not valid JSON."""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, obj):
    """Write JSON so a reader never sees a half-written file."""
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.' + os.path.basename(path) + '.')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def read_jsonl(path):
    """Every valid line of a JSON-lines file, in order (a missing file gives an empty list)."""
    out = []
    try:
        with open(path, encoding='utf-8', errors='ignore') as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def append_jsonl(path, obj):
    """Add one line to a JSON-lines file."""
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
