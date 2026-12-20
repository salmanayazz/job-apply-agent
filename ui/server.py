"""HTTP server for the review UI (127.0.0.1 only). Standard library only."""
import ipaddress
import json
import os
import re
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store

STATIC = os.path.join(store.HERE, 'static')
AID = r'(\d{8}T\d{6}Z_[0-9a-f]{12})'
# third-party HTML: no scripts, no network except images and fonts the page links to, no forms
POSTING_CSP = ("default-src 'none'; img-src data: https: http:; style-src 'unsafe-inline' data: https: http:; "
               "font-src data: https: http:; media-src data:; form-action 'none'; sandbox allow-popups allow-popups-to-escape-sandbox")


OPEN = [False]  # serve(..., open_all=True): any client address and any Host name (DNS names work)
EXTRA_HOSTS = []  # serve(..., allow_hosts=[...]): DNS names you chose, e.g. 'jobs.home.arpa', or '.home.arpa' for a whole domain
CGNAT = ipaddress.ip_network('100.64.0.0/10')  # Tailscale and similar VPNs hand out these


def private_client(addr):
    """Loopback, RFC 1918, link-local, IPv6 ULA, or a CGNAT/VPN address: never the open internet."""
    try:
        ip = ipaddress.ip_address(addr.split('%')[0])
    except ValueError:
        return False
    if getattr(ip, 'ipv4_mapped', None):
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or (ip.version == 4 and ip in CGNAT)


def allowed_host(host_header):
    """The Host header must name this machine (an IP address, localhost, or its own host name). A public site that
    points its DNS name at a private address (DNS rebinding) sends its own name and is refused."""
    h = (host_header or '').strip().lower()
    h = h[1:h.index(']')] if h.startswith('[') and ']' in h else h.rsplit(':', 1)[0] if h.count(':') == 1 else h
    if not h:
        return False
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    h = h.rstrip('.')
    for name in EXTRA_HOSTS:
        name = name.strip().lower().rstrip('.')
        if name == '*' or name and (h == name or (name.startswith('.') and h.endswith(name))):
            return True
    me = socket.gethostname().lower()
    return h in ('localhost', me, me + '.local', me + '.lan', socket.getfqdn().lower())


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def refuse(self):
        """True (and a 403 sent) when the client is outside the private network or the Host header is foreign."""
        if OPEN[0] or (private_client(self.client_address[0]) and allowed_host(self.headers.get('Host'))):
            return False
        self.send(403, {'error': 'only clients on the private network, addressing this machine by IP or host name; '
                                 'add a DNS name with serve --allow-host NAME',
                        'host': self.headers.get('Host'), 'client': self.client_address[0]})
        return True

    def cross_site(self):
        """True (and a 403 sent) when a browser says a change request came from another site: its Origin must be this
        address (same host and port as the Host header) and Sec-Fetch-Site, when sent, same-origin. Scripts and curl
        send neither header and pass."""
        origin, site = self.headers.get('Origin'), (self.headers.get('Sec-Fetch-Site') or '').lower()
        own = (self.headers.get('Host') or '').strip().lower()
        if (site in ('', 'same-origin', 'none')
                and (origin is None or (urlsplit(origin).netloc.lower() == own and own))):
            return False
        self.send(403, {'error': 'change requests must come from this page', 'origin': origin})
        return True

    def send(self, code, body, ctype='application/json', extra=None):
        if isinstance(body, (dict, list)) or body is None:
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.refuse():
            return
        u = urlsplit(self.path)
        path, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if path in ('/', '/index.html'):
                with open(os.path.join(STATIC, 'index.html'), 'rb') as f:
                    return self.send(200, f.read(), 'text/html; charset=utf-8')
            if path == '/api/sources':
                return self.send(200, store.job_sources())
            if path == '/api/settings':
                return self.send(200, store.settings())
            if path == '/api/settings/models':
                return self.send(200, store.models())
            if path == '/api/pipeline':
                return self.send(200, store.pipeline_status())
            if path == '/api/agents':
                return self.send(200, store.agents())
            if path == '/api/agents/pipeline-log':
                return self.send(200, store.pipeline_log(q.get('lines')))
            m = re.fullmatch('/api/agents/([a-z]+)/([^/]+)', path)
            if m:
                return self.send(200, store.agent_events(m.group(1), m.group(2), q.get('after')))
            if path == '/api/questions':
                return self.send(200, store.open_questions(q.get('all') == '1'))
            if path == '/api/rounds':
                return self.send(200, {'rounds': store.rounds(), 'totals': store.totals()})
            if path == '/api/attempts':
                aud = {'yes': True, 'no': False}.get((q.get('audited') or '').lower())
                ret = {'yes': True, 'no': False}.get((q.get('retried') or '').lower())
                return self.send(200, store.attempts(q.get('run'), q.get('q'), q.get('status'), aud, ret))
            m = re.fullmatch('/api/attempts/' + AID, path)
            if m:
                return self.send(200, store.get(m.group(1)))
            m = re.fullmatch('/attempts/' + AID + r'/(posting\.html|posting\.txt|resume\.pdf)', path)
            if m:
                f = os.path.join(store._dir(m.group(1)), m.group(2))
                if not os.path.exists(f):
                    return self.send(404, {'error': 'not recorded for this attempt'})
                with open(f, 'rb') as fh:
                    data = fh.read()
                ext = os.path.splitext(m.group(2))[1]
                # ?download=1: save it as "Company - role.html|.txt|.pdf" instead of showing it
                disp = 'attachment' if q.get('download') else 'inline'
                name = store.download_name(m.group(1), ext)
                extra = {'Content-Disposition': "%s; filename=\"%s\"; filename*=UTF-8''%s" % (disp, name, quote(name))}
                if ext == '.html':
                    extra['Content-Security-Policy'] = POSTING_CSP
                    return self.send(200, data, 'text/html; charset=utf-8', extra)
                if ext == '.txt':
                    return self.send(200, data, 'text/plain; charset=utf-8', extra)
                return self.send(200, data, 'application/pdf', extra)
            return self.send(404, {'error': 'not found'})
        except store.Err as e:
            return self.send(404, {'error': str(e)})

    def _body(self):
        # JSON only: a cross-site page cannot send this content type without a preflight, which this server never grants
        if (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'application/json':
            raise store.Err('send Content-Type: application/json')
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')

    def do_POST(self):
        if self.refuse() or self.cross_site():
            return
        path = urlsplit(self.path).path
        try:
            body = self._body()
            m = re.fullmatch('/api/attempts/' + AID, path)
            if m:
                return self.send(200, store.set_review(m.group(1), body.get('verdict'), body.get('notes')))
            m = re.fullmatch('/api/attempts/' + AID + '/reapply', path)
            if m:
                return self.send(200, store.request_reapply(m.group(1), body.get('note') or ''))
            m = re.fullmatch('/api/attempts/' + AID + '/audit', path)
            if m:
                return self.send(200, store.set_audit(m.group(1), bool(body.get('audited', True)), body.get('by') or 'owner',
                                                      body.get('note')))
            m = re.fullmatch('/api/attempts/' + AID + '/manual', path)
            if m:
                return self.send(200, store.mark_manual(m.group(1), note=body.get('note') or ''))
            m = re.fullmatch('/api/attempts/' + AID + '/fetch-posting', path)
            if m:
                return self.send(200, store.fetch_posting(m.group(1), body.get('url') or None))
            m = re.fullmatch(r'/api/sources/([a-z0-9-]+)', path)
            if m:
                if not isinstance(body.get('enabled'), bool):
                    raise store.Err('send {"enabled": true|false}')
                return self.send(200, store.set_job_source(m.group(1), body['enabled']))
            if path == '/api/settings':
                return self.send(200, store.save_settings(body))
            if path == '/api/settings/test':
                return self.send(200, store.test_endpoint())
            if path in ('/api/pipeline/pause', '/api/pipeline/resume'):
                return self.send(200, store.set_paused(path.endswith('pause')))
            m = re.fullmatch(r'/api/questions/([0-9a-f]{12})', path)
            if m:
                return self.send(200, store.answer_question(m.group(1), str(body.get('answer') or '')))
            if path == '/api/manual':
                return self.send(200, store.mark_manual(None, *(str(body.get(k) or '') for k in ('url', 'company', 'role', 'location',
                                                                                                 'note'))))
            if path == '/api/lookup':
                return self.send(200, store.lookup(str(body.get('url') or '')))
            if path == '/api/refresh':
                return self.send(200, {'created': store.refresh(force=True)})
            return self.send(404, {'error': 'not found'})
        except (store.Err, ValueError) as e:
            return self.send(400, {'error': str(e)})

    def do_DELETE(self):
        if self.refuse() or self.cross_site():
            return
        path = urlsplit(self.path).path
        try:
            self._body()
            m = re.fullmatch('/api/attempts/' + AID + '/reapply', path)
            if m:
                return self.send(200, store.cancel_reapply(m.group(1)))
            return self.send(404, {'error': 'not found'})
        except (store.Err, ValueError) as e:
            return self.send(400, {'error': str(e)})


def make(port, host='127.0.0.1'):
    return ThreadingHTTPServer((host, port), H)


def serve(port=8765, host='127.0.0.1', open_all=False, allow_hosts=()):
    OPEN[0] = open_all
    EXTRA_HOSTS[:] = list(allow_hosts or ())
    store.refresh(force=True)
    urls = ['http://127.0.0.1:%d' % port]
    if host not in ('127.0.0.1', 'localhost'):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('10.255.255.255', 1))  # no packet is sent: just picks the LAN interface
            urls.append('http://%s:%d' % (s.getsockname()[0], port))
            s.close()
        except OSError:
            pass
        urls.append('http://%s:%d' % (socket.gethostname(), port))
    print(json.dumps({'serving': urls, 'listening_on': host, 'clients': 'anyone who can reach the port' if open_all else 'private network only'}), flush=True)
    make(port, host).serve_forever()
