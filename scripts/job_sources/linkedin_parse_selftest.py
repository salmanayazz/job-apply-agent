#!/usr/bin/env python3
"""Offline checks for linkedin_parse.py (search cards, detail pages, ages) and build_queue.py's company|title dedupe.
No network: the pages below are trimmed copies of LinkedIn's guest markup."""
import importlib.util
import os
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # scripts/
import config  # noqa: E402  (every scripts/ subfolder on sys.path, .env read)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


lp = load('lp', config.script('linkedin_parse.py'))
bad = 0


def check(name, ok, got=''):
    global bad
    bad += not ok
    print('PASS' if ok else 'FAIL', name, '' if ok else repr(got)[:300])


CARD = '''<li>
  <div class="base-card base-search-card job-search-card" data-entity-urn="urn:li:jobPosting:%s">
    <a class="base-card__full-link" href="https://ca.linkedin.com/jobs/view/x-%s?position=1"></a>
    <div class="base-search-card__info">
      <h3 class="base-search-card__title">
        %s
      </h3>
      <h4 class="base-search-card__subtitle">
        <a class="hidden-nested-link" href="https://www.linkedin.com/company/acme">
          %s
        </a>
      </h4>
      <div class="base-search-card__metadata">
        <span class="job-search-card__location">
          %s
        </span>
        <time class="job-search-card__listdate--new" datetime="2026-11-26">
          %s
        </time>
      </div></div></div></li>'''
page = '<!DOCTYPE html>' + ''.join(CARD % c for c in (
    ('111', '111', 'Software Engineer Intern &amp; Tools', 'Acme', 'Toronto, Ontario, Canada', '5 hours ago'),
    ('222', '222', 'Backend Intern', 'Beta Corp', 'Remote', '30 minutes ago'),
    ('333', '333', 'Data Intern', 'Gamma', 'Austin, TX', '')))
cards = lp.parse_cards(page)
check('three cards parsed', len(cards) == 3, cards)
check('card fields', cards[0] == dict(id='111', title='Software Engineer Intern & Tools', company='Acme',
                                      location='Toronto, Ontario, Canada', age=5), cards[0])
check('minutes age', abs(cards[1]['age'] - 0.5) < 1e-9, cards[1])
check('no age text -> None', cards[2]['age'] is None, cards[2])
check('day age', lp.age_hours('2 days ago') == 48)
check('intern titles kept, full-time and new grad dropped', all(lp.INTERN_RE.search(t) for t in ('Software Engineering Co-Op', 'Intern - Software Engineer', 'Software Internship')) and not any(lp.INTERN_RE.search(t) for t in ('Software Engineer I', 'Software Engineer - New Grad 2026', 'Internal Tools Engineer')))
check('work model from location', lp.work_model('Remote') == 'Remote' and lp.work_model('Austin, TX') == '')

OFFSITE = '''<button class="sign-up-modal__outlet top-card-layout__cta" data-modal="job-details-topcard-apply-modal">Apply
<icon data-svg-class-name="apply-button__offsite-apply-icon-svg"></icon></button>
<ul><li><h3>Seniority level</h3><span class="description__job-criteria-text description__job-criteria-text--criteria">
  Internship </span></li><li><span class="description__job-criteria-text description__job-criteria-text--criteria">
  Full-time </span></li></ul>
<div class="show-more-less-html__markup">About us.<ul><li>Pursuing a Bachelor's degree, graduating in 2028</li>
<li>Knows Python</li></ul><p>Must be a U.S. citizen.</p></div>'''
ONSITE = '<button class="apply-button" data-tracking-control-name="public_jobs_apply-link-onsite"> Apply </button>'
CLOSED = OFFSITE.replace('About us.', 'No longer accepting applications. About us.')
kind, closed, snip = lp.parse_detail(OFFSITE)
check('offsite apply', kind == 'offsite' and not closed, (kind, closed))
check('snippet has criteria and eligibility sentences',
      snip.startswith('Internship / Full-time') and 'graduating in 2028' in snip and 'U.S. citizen' in snip
      and 'Python' not in snip, snip)
check('easy apply', lp.parse_detail(ONSITE)[0] == 'easy')
check('closed', lp.parse_detail(CLOSED)[1] is True)
check('unknown when no apply button', lp.parse_detail('<html></html>')[0] == 'unknown')

# build_queue: a LinkedIn row for a role already handled from another source is dropped by company|title.
with tempfile.TemporaryDirectory() as d:
    with open(os.path.join(d, 'attempted_jobs.txt'), 'w') as f:
        f.write('2026-11-27T22:09:09Z | https://jobright.ai/jobs/info/x | acme|software engineer intern summer2027|'
                'toronto on | FAILED | 1 | x\n')
    with open(os.path.join(d, 'applied_jobs.txt'), 'w') as f:
        f.write('2026-11-27T20:45:52Z | Etched | Infra Intern | https://jobs.ashbyhq.com/e/1 | '
                'https://jobright.ai/jobs/info/y | etched|infrastructure engineering projects intern|san jose ca\n')
    bq = load('bq', config.script('build_queue.py'))
    bq.DATA = d
    got = bq.handled_company_titles()
    check('handled from attempted', bq.company_title('Acme', 'Software Engineer Intern - Summer-2027') in got, got)
    check('handled from applied', bq.company_title('Etched', 'Infrastructure Engineering & Projects Intern') in got, got)
    check('other roles not handled', bq.company_title('Acme', 'Backend Intern') not in got, got)

print('%s: %d failed' % ('OK' if not bad else 'FAILED', bad))
sys.exit(1 if bad else 0)
