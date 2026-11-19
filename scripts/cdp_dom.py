#!/usr/bin/env python3
"""READ-ONLY DOM inspector for the VM Chrome (remote debugging port 9222). Standard library only.
It never clicks, types, scrolls or navigates; all interaction stays on VNC.

Usage:
  cdp_dom.py            report on the visible tab: url, title, scroll state, EVERY visible clickable element (links, buttons, custom button elements; no keyword filter, YOU decide which one is the apply or next control), form fields
  cdp_dom.py --text     also print the first 3000 characters of the page text (eligibility wording)
  cdp_dom.py --tabs     list all open tabs (title and url)

Button x,y are APPROXIMATE VNC screen coordinates (1280x800). scroll_needed_px is how far to scroll down
(negative = up) to bring the button to mid screen. Always confirm with a screenshot before clicking.
Field values are never printed, only whether a field is filled. Content inside cross-origin iframes
(for example embedded Greenhouse or Ashby forms) cannot be read; the iframe URLs are listed instead.
"""
import base64
import json
import os
import socket
import struct
import sys
import urllib.request

PORT = 9222


def tabs():
    data = json.load(urllib.request.urlopen('http://127.0.0.1:%d/json/list' % PORT, timeout=5))
    return [t for t in data if t.get('type') == 'page']


class WS:
    def __init__(self, url):
        hostport, path = url[5:].split('/', 1)
        host, port = hostport.split(':')
        self.s = socket.create_connection((host, int(port)), timeout=20)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ('GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (path, hostport, key))
        self.s.sendall(req.encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError('websocket handshake failed')
            buf += chunk
        head, self.rest = buf.split(b'\r\n\r\n', 1)
        if b' 101 ' not in head.split(b'\r\n')[0]:
            raise RuntimeError('websocket upgrade refused: ' + head.split(b'\r\n')[0].decode())
        self.n = 0

    def _read(self, n):
        while len(self.rest) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise RuntimeError('connection closed')
            self.rest += chunk
        out, self.rest = self.rest[:n], self.rest[n:]
        return out

    def send(self, text):
        data = text.encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack('>H', n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack('>Q', n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b''
        while True:
            b1, b2 = self._read(2)
            op, fin, n = b1 & 0x0F, b1 & 0x80, b2 & 0x7F
            if n == 126:
                n = struct.unpack('>H', self._read(2))[0]
            elif n == 127:
                n = struct.unpack('>Q', self._read(8))[0]
            payload = self._read(n)
            if op == 8:
                raise RuntimeError('connection closed by Chrome')
            if op in (9, 10):
                continue
            msg += payload
            if fin:
                return msg.decode('utf-8', 'replace')

    def evaluate(self, expression):
        self.n += 1
        mid = self.n
        self.send(json.dumps({'id': mid, 'method': 'Runtime.evaluate',
                              'params': {'expression': expression, 'returnByValue': True}}))
        while True:
            r = json.loads(self.recv())
            if r.get('id') == mid:
                if 'error' in r:
                    raise RuntimeError(str(r['error']))
                res = r['result']
                if 'exceptionDetails' in res:
                    raise RuntimeError(str(res['exceptionDetails'].get('text')))
                return res['result'].get('value')


JS = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dom.js'), encoding='utf-8').read()


def main():
    ts = tabs()
    if '--tabs' in sys.argv:
        for i, t in enumerate(ts):
            print(i, '|', t['title'][:70], '|', t['url'][:120])
        return
    chosen = None
    for t in ts:
        ws = WS(t['webSocketDebuggerUrl'])
        if ws.evaluate('document.visibilityState') == 'visible':
            chosen = ws
            break
    if chosen is None:
        print('ERROR: no visible tab found', file=sys.stderr)
        sys.exit(2)
    info = json.loads(chosen.evaluate(JS))
    print('URL: ' + info['url'])
    print('TITLE: ' + info['title'])
    print('READY: %s  scrollY=%d  page_height=%d  viewport_height=%d  at_bottom=%s' % (
        info['ready'], info['scrollY'], info['page_height'], info['viewport_height'], info['at_bottom']))
    print('CLICKABLE ELEMENTS (text | tag | in_viewport | disabled | x,y | scroll_needed_px | href), all visible ones, unfiltered:')
    for b in info['buttons']:
        print('  %s | %s | %s | %s | %d,%d | %d | %s' % (b['text'], b['tag'], b['in_viewport'], b['disabled'], b['x'], b['y'], b['scroll_needed_px'], b['href']))
    if not info['buttons']:
        print('  (none found in the top document; the page may be inside an iframe, see IFRAMES)')
    print('FIELDS (label | type | required | filled):')
    for f in info['fields']:
        print('  %s | %s | %s | %s' % (f['label'], f['type'], f['required'], f['filled']))
    if not info['fields']:
        print('  (none)')
    if info.get('same_origin_iframes'):
        print('NOTE: %d same-origin iframe(s) were read; their items are tagged [in iframe]' % info['same_origin_iframes'])
    if info['iframes']:
        print('IFRAMES (cross-origin, contents NOT readable here): ' + ' ; '.join(info['iframes']))
    if '--text' in sys.argv:
        print('PAGE TEXT:')
        print(chosen.evaluate('document.body.innerText.slice(0, 3000)'))


main()
