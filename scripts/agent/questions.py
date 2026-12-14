#!/usr/bin/env python3
"""Questions the applicant could not answer: a fact the profile lacks. Standard library only.

  questions.py list [--all]     open questions (JSON lines); --all adds answered ones
  questions.py answer ID TEXT   answer one: the fact goes into applicant_profile.txt and the listing is queued again

When an application ends BLOCKED on a missing fact, the pipeline calls ask(): the question is saved here, and the owner
gets a Discord ping. Answering it (review UI, Questions) appends a "Q: ... A: ..." pair to the profile, so every later
application can use the fact, and queues the listing with reapply.add() so it is tried once more.
Kept in data/questions.jsonl, one event per line ('ask', then 'answer').
"""
import hashlib
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)
import jsonfile  # noqa: E402

DATA = os.environ.get('JOB_APPS_DATA_DIR') or config.DATA_DIR
PATH = os.path.join(DATA, 'questions.jsonl')
HEADER = 'Answered questions (added from the review UI; each answer is a fact about the applicant):'


class Err(Exception):
    pass


def all_questions():
    """Every question, oldest first, with 'answer' and 'answered_at' filled in once answered."""
    by = {}
    for e in jsonfile.read_jsonl(PATH):
        if e.get('event') == 'ask':
            by[e['id']] = dict(e, answer='', answered_at='')
        elif e.get('event') == 'answer' and e.get('id') in by:
            by[e['id']].update(answer=e.get('answer', ''), answered_at=e.get('ts', ''))
    return list(by.values())


def open_questions():
    return [q for q in all_questions() if not q['answered_at']]


def make_id(url_key, label):
    return hashlib.sha1(('%s\n%s' % (url_key, label.strip().lower())).encode()).hexdigest()[:12]


def ask(attempt_id, row, label, question=''):
    """Save a question for a listing (a queue row dict). An open question for the same field of the same listing is
    returned as it is. The row's company, title and so on are kept so the listing can be queued again on the answer."""
    uk = row.get('uk') or row.get('url', '')
    qid = make_id(uk, label)
    for q in open_questions():
        if q['id'] == qid:
            return q
    q = {'event': 'ask', 'id': qid, 'attempt': attempt_id or '', 'url_key': uk, 'field': label.strip(),
         'question': question or 'The application asks for "%s" and the profile has no answer. What should it say?' % label.strip(),
         'asked_at': jsonfile.utc_now(), 'company': row.get('company', ''), 'title': row.get('title', ''), 'location': row.get('location', ''),
         'country': row.get('country', ''), 'role_key': row.get('rk', ''), 'listing_url': row.get('url', '')}
    jsonfile.append_jsonl(PATH, q)
    return dict(q, answer='', answered_at='')


def _add_to_profile(q, answer):
    import portfolio
    path = portfolio.PROFILE
    try:
        text = open(path, encoding='utf-8').read()
    except FileNotFoundError:
        text = ''
    add = ''
    if HEADER not in text:
        add += ('\n' if text and not text.endswith('\n') else '') + ('\n' if text else '') + HEADER + '\n'
    elif not text.endswith('\n'):
        add += '\n'
    add += 'Q: %s\nA: %s\n' % (' '.join(q['question'].split()), ' '.join(answer.split()))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(add)


def answer(qid, text):
    """Record the owner's answer, add it to the profile and queue the listing again."""
    text = (text or '').strip()
    if not text:
        raise Err('the answer is empty')
    q = next((x for x in open_questions() if x['id'] == qid), None)
    if not q:
        raise Err('no open question %r' % qid)
    _add_to_profile(q, text)
    jsonfile.append_jsonl(PATH, {'event': 'answer', 'id': qid, 'answer': text, 'ts': jsonfile.utc_now()})
    import reapply
    if q.get('url_key') and q.get('role_key'):
        reapply.add(q['url_key'], q['role_key'], q['company'], q['title'], q.get('location', ''), q.get('country', ''),
                    q.get('listing_url', ''), 'answered question: %s' % q['field'], q.get('attempt', ''))
    return dict(q, answer=text, answered_at=jsonfile.utc_now())


def main(argv):
    if argv[:1] == ['list']:
        for q in (all_questions() if '--all' in argv else open_questions()):
            print(json.dumps(q, ensure_ascii=False))
    elif argv[:1] == ['answer'] and len(argv) == 3:
        q = answer(argv[1], argv[2])
        print('answered; %s - %s queued again' % (q['company'], q['title']))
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
