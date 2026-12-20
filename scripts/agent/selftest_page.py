#!/usr/bin/env python3
"""A fake form page for the agent selftests: FakePage.browser(script, argv, timeout) answers the browser commands the
tools run (cdp_dom --json/--refs, cdp_act's commands, simplify_autofill) from an in-memory page, the way the browser
daemon would, and records every command. No browser, no network."""
import json
import os
import re


def opt(ref, text, selected=False):
    return {'ref': ref, 'text': text, 'selected': selected}


def question(ref, label, type_='text', required=False, filled=False, value='', options=(), **extra):
    """A question as `cdp_dom --json --answers` prints it."""
    return dict({'ref': ref, 'label': label, 'type': type_, 'required': required, 'filled': filled, 'invalid': False,
                 'value': value, 'options': list(options)}, **extra)


def standard_questions():
    """A text box, a dropdown and a combobox that list nothing, a file slot, a radio group, a native select, a row of
    buttons that shows no selected state, a trap field and an optional box."""
    return [
        question('e1', 'Phone', required=True, filled=True, value='000'),
        question('e2', 'Country', 'dropdown', required=True),
        question('e3', 'Resume', 'file', required=True),
        question('e4', 'Nickname'),
        question('', 'Authorized to work in Canada', 'radio', required=True, options=[opt('e10', 'Yes'), opt('e11', 'No')]),
        question('e5', 'Province', 'select', required=True, options=[opt('', 'Alberta'), opt('', 'British Columbia')]),
        question('e6', 'City', 'combobox'),
        question('', 'Open to relocation', 'buttons', options=[opt('e20', 'Yes', None), opt('e21', 'No', None)], value='(selected state not shown)'),
        question('e7', 'Leave empty (robots only)', trap=True),
    ]


class FakePage:
    def __init__(self, questions=None, url='https://boards.greenhouse.io/acme/jobs/1/apply'):
        self.q = questions if questions is not None else standard_questions()
        self.listing = {'e2': {'n': 3, 'options': ['Canada', 'United States', 'Other'], 'left_open': True},
                        'e6': {'n': 80, 'options': ['Toronto', 'Vancouver'], 'left_open': False}}
        self.commands, self.errors, self.url, self.messages, self.captcha = [], None, url, [], []
        self.broken = set()      # refs whose set commands report success but change nothing
        self.links = set()       # URLs the page links to
        self.buttons = {'e90': 'Next', 'e91': 'Submit application', 'e92': 'Add another'}
        self.clicked = []
        self.simplify = 0
        self.focus = None
        self.opened = {}         # option ref -> (question, text) of the list open now

    # ---- the page model
    def find(self, ref):
        return next(q for q in self.q if q['ref'] == ref or any(o['ref'] == ref for o in q['options']))

    def has(self, ref):
        return any(q['ref'] == ref or any(o['ref'] == ref for o in q['options']) for q in self.q)

    def pick(self, ref, value):  # native select: add one pick (a multi-select keeps the others)
        q = self.find(ref)
        for o in q['options']:
            o['selected'] = o['selected'] and bool(q.get('multiple')) or o['text'] == value
        q['filled'] = True
        q['value'] = ', '.join(o['text'] for o in q['options'] if o['selected'])

    def tick(self, ref, on):  # a checkbox or radio option, or a single checkbox
        q = self.find(ref)
        if q['options']:
            for o in q['options']:
                if o['ref'] == ref:
                    o['selected'] = on
                elif q['type'] == 'radio' and on:
                    o['selected'] = False
            q['filled'] = any(o['selected'] for o in q['options'])
        else:
            q['filled'] = on

    def set(self, ref, value):
        q = self.find(ref)
        if q['type'] == 'buttons':  # the page shows no state for these
            return
        if q['options'] and q['type'] != 'buttons':
            picks = value.splitlines()
            for o in q['options']:
                o['selected'] = o['text'] in picks
            q['filled'] = bool(picks)
            q['value'] = ', '.join(picks)
        else:
            q.update(value=value, filled=bool(value))

    def next_step(self):  # the same URL now shows a different step of the form: other questions, new refs
        self.q = [question('e50', 'Why us', 'textarea', required=True), question('e51', 'Visa status', 'select', options=[opt('', 'None')])]

    # ---- what the browser prints
    def state(self):
        return '-> %s | Apply | scrollY=0/1500 at_bottom=False ready=complete tabs=1' % self.url

    def dom(self, argv):
        if self.errors:
            return 2, json.dumps({'error': self.errors})
        if '--json' in argv:
            return 0, json.dumps({'url': self.url, 'title': 'Apply', 'questions': self.q, 'actions': [], 'errors': self.messages,
                                  'captcha': self.captcha})
        lines = ['URL: %s' % self.url, 'QUESTIONS:'] + ['  %s | %s | %s | filled=%s' % (q['ref'] or 'g', q['label'], q['type'], q['filled']) for q in self.q]
        lines += ['CLICKABLE:'] + ['  %s | %s | button' % kv for kv in self.buttons.items()]
        return 0, '\n'.join(lines)

    def browser(self, script, argv, timeout=None):
        argv = [str(a) for a in argv]
        self.commands.append([script] + argv)
        if script == 'cdp_dom':
            return self.dom(argv)
        if script == 'simplify_autofill':
            self.simplify += 1
            return 0, 'clicked Autofill\nAutofill complete: Required 3/5'
        if script != 'cdp_act':
            return 1, 'ERROR: unknown script %s' % script
        cmd, o = argv[0], self.opts(argv[1:])
        ref = o.get('--ref')
        if ref and cmd not in ('click',) and not self.has(ref) and cmd != 'dropdown':
            return 2, 'ERROR: ref %s is gone (the page changed); run cdp_dom.py --refs again' % ref
        if cmd == 'look':
            with open(argv[1], 'wb') as f:
                f.write(b'\x89PNG\r\n\x1a\nfake')
            return 0, json.dumps({'url': self.url, 'x': 0, 'y': 0, 'w': 1280, 'h': 720, 'dpr': 1, 'path': argv[1], 'tab': 't0'})
        if cmd == 'tabs':
            return 0, '0 | t0 | active | Apply | %s\n%s' % (self.url, self.state())
        if cmd == 'has-link':
            return (0, 'linked') if argv[1] in self.links else (1, 'not linked')
        if cmd in ('goto', 'new'):
            self.url = argv[1]
            return 0, 'opened\n' + self.state()
        if cmd == 'click':
            text = self.buttons.get(ref) or (self.find(ref)['label'] if ref and self.has(ref) else '')
            if ref and self.has(ref) and self.find(ref)['options']:
                text = next(x['text'] for x in self.find(ref)['options'] if x['ref'] == ref)
            if '--xy' in argv:
                text = 'Submit application' if int(argv[argv.index('--xy') + 2]) > 600 else 'Yes'
            if o.get('--deny') and re.search(o['--deny'], text, re.I):
                return 3, 'REFUSED: button %r is a control this agent may not click' % text
            self.clicked.append(ref or 'xy')
            if ref in self.opened:
                q, text = self.opened.pop(ref)
                if q['ref'] not in self.broken:
                    q.update(value=text, filled=True)
            return 0, 'click button %r\n%s' % (text, self.state())
        if cmd == 'focus':
            return 0, json.dumps({'tag': 'input', 'label': self.focus or ''})
        if cmd == 'type-text':
            return 0, 'typed %d characters at the focus\n%s' % (len(o.get('--value', '')), self.state())
        if cmd == 'key':
            return 0, 'pressed %s\n%s' % (argv[1], self.state())
        if cmd == 'scroll':
            return 0, self.state()
        if ref in self.broken:
            return 0, '%s ok (the page did not change)\n%s' % (cmd, self.state())
        if cmd == 'type':
            if o.get('--secret'):
                return 0, 'typed the %s (entry: default)\n%s' % (o['--secret'], self.state())
            self.set(ref, o.get('--value', ''))
        elif cmd == 'select':
            self.pick(ref, o['--value'])
        elif cmd == 'check':
            self.tick(ref, '--off' not in o)
        elif cmd == 'upload':
            self.set(ref, os.path.basename(o['--file']))
        elif cmd == 'dropdown' and '--list' in o:
            d = self.listing[ref]
            opts = [{'ref': 'e%d' % (900 + i), 'text': t} for i, t in enumerate(d['options'])]
            self.opened.update({x['ref']: (self.find(ref), x['text']) for x in opts})
            return 0, 'dropdown %r\n%s\n%s' % (ref, json.dumps({'n': d['n'], 'options': opts, 'left_open': d['left_open']}), self.state())
        elif cmd == 'dropdown':
            q = self.find(ref)
            self.set(ref, ', '.join(filter(None, [q['value'], o['--value']])) if q.get('multiple') else o['--value'])
        return 0, '%s ok\n%s' % (cmd, self.state())

    FLAGS = ('--clear', '--off', '--list', '--json', '--force')

    @classmethod
    def opts(cls, args):
        out, i = {}, 0
        while i < len(args):
            if args[i] in cls.FLAGS:
                out[args[i]] = True
                i += 1
            elif args[i].startswith('--'):
                out[args[i]] = args[i + 1] if i + 1 < len(args) else ''
                i += 2
            else:
                i += 1
        return out

    def acts(self, sub=None):
        """The cdp_act commands run so far (argv without the script name), or only those of one subcommand."""
        return [c[1:] for c in self.commands if c[0] == 'cdp_act' and (sub is None or c[1] == sub)]
