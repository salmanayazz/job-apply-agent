#!/usr/bin/env python3
"""Prescreen Jobright listings over the CLI (no browser). Thin wrapper over screen_queue.py (same fetch, same cache).
Usage: prescreen.py JOB_ID_OR_URL [...]
Prints one line per listing:  id | company | title | published | FLAGS | exact graduation/enrollment/degree sentences
FLAGS: TITLE_MASTERS, TITLE_PHD, EDU_SNIPPET, NO_DATA (no qualification text), or NONE. This script never decides
eligibility; `screen_queue.py next` does the same and also applies the skip rules.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402,F401  (every scripts/ subfolder on sys.path, .env read)
import screen_queue  # noqa: E402


def main():
    for arg in sys.argv[1:]:
        jid = screen_queue.job_id(arg) or arg
        jr, html = screen_queue.fetch_jobright('https://jobright.ai/jobs/info/' + jid)
        if not jr:
            print('%s | ? | ? | ? | NO_DATA | page had no listing data' % jid)
            continue
        title = jr.get('jobTitle') or ''
        company = screen_queue.jobright_company(html).get('companyName') or ''
        sentences = screen_queue.edu_sentences(jr)
        flags = screen_queue.page_flags(jr, sentences, title)
        print(' | '.join([jid, company, title[:90], str(jr.get('publishTime') or ''), ','.join(flags) or 'NONE',
                          ' // '.join(sentences[:4])]))


if __name__ == '__main__':
    main()
