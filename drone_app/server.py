"""The web server for the screen. It runs in its own process, so a busy page can't slow a flight.

Only this computer can reach it (127.0.0.1). Every request needs a random word made at each
start, in a header that other web pages can't send. It knows nothing about flying: it passes
presses on, and passes the flight's news back.
"""

import collections
import hmac
import json
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from drone_app import setups

HERE = '127.0.0.1'
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web')
FILES = {'/': ('page.html', 'text/html'), '/page.css': ('page.css', 'text/css'),
         '/fonts/gabarito.woff2': ('fonts/gabarito.woff2', 'font/woff2'),
         '/fonts/onest.woff2': ('fonts/onest.woff2', 'font/woff2')}
FILES |= {'/' + name: (name, 'text/javascript') for name in (
    'page.js', 'link.js', 'stage.js', 'effects.js', 'room3d.js', 'lib/three.js',
    'lib/OrbitControls.js', 'lib/RoundedBoxGeometry.js', 'lib/Reflector.js', 'lib/Pass.js',
    'lib/UnrealBloomPass.js', 'lib/CopyShader.js', 'lib/LuminosityHighPassShader.js')}
ROOM_FILES = {'/room/room.js': ('room.js', 'text/javascript')}
ROOM_FILES |= {'/room/%s.webp' % name: (name + '.webp', 'image/webp') for name in (
    'carpet', 'ceiling', 'wall', 'sheet', 'fleece', 'cloth', 'board', 'oak', 'cherry',
    'shell-day', 'shell-night', 'things-day', 'things-night')}
TO_THE_FLIGHT = {'press', 'line', 'check', 'cancel', 'back', 'drawn', 'steer', 'connect',
                 'disconnect', 'lift'}
MOST_BYTES = 20_000
FRAMES_KEPT = 10                   # a slow page skips pictures instead of falling behind
RULES = {'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' "
                                    "'unsafe-inline'; connect-src 'self'; font-src 'self'; "
                                    "img-src 'self'; frame-ancestors 'none'",
         'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-store',
         'Cross-Origin-Resource-Policy': 'same-origin', 'Referrer-Policy': 'no-referrer'}


def room_folder():
    """The finished 3D room, or None. It isn't in this repo: it lies next to the main folder."""
    main = os.path.dirname(os.path.dirname(WEB))
    folder = os.environ.get('SENTINEL_ROOM') or os.path.join(os.path.dirname(main), 'drone-room')
    whole = all(os.path.isfile(os.path.join(folder, name)) for name, _ in ROOM_FILES.values())
    return folder if whole else None


class News:
    """The newest news for every open page. Nobody here ever waits for a slow page."""

    def __init__(self):
        self.ready = threading.Condition()
        self.info, self.info_number = None, 0
        self.frames = collections.deque(maxlen=FRAMES_KEPT)     # (number, text)
        self.frame_number = 0
        self.stage, self.over = 'ready', False

    def add(self, kind, data):
        text = json.dumps([kind, data], allow_nan=False)
        with self.ready:
            if kind == 'info':
                self.info, self.stage = text, data['stage']
                self.info_number += 1
            else:
                self.frame_number += 1
                self.frames.append((self.frame_number, text))
            self.ready.notify_all()

    def end(self):
        with self.ready:
            self.over = True
            self.ready.notify_all()

    def after(self, info_number, frame_number):
        """Wait for something new. Returns (lines, info number, frame number)."""
        with self.ready:
            self.ready.wait_for(lambda: self.over or self.info_number > info_number
                                or self.frame_number > frame_number, timeout=5)
            lines = [self.info] if self.info_number > info_number else []
            lines += [text for number, text in self.frames if number > frame_number]
            return lines, self.info_number, self.frame_number


def make_server(word, port, news, pass_on, real=False, quick=False):
    """pass_on(what, data) gives something to the flight."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        disable_nagle_algorithm = True       # a press goes out right away

        def log_message(self, *_):
            pass

        def allowed(self, needs_word=True):
            """Is this our own page, on this computer?"""
            own = '%s:%d' % (HERE, self.server.server_port)
            fine = self.headers.get('Host') == own and \
                self.headers.get('Origin') in (None, 'http://' + own)
            if needs_word:
                given = self.headers.get('X-Sentinel', '').encode('utf-8', 'replace')
                fine = fine and hmac.compare_digest(given, word.encode())
            if not fine:
                self.answer(403, b'no', 'text/plain')
            return fine

        def answer(self, code, body, kind='application/json'):
            self.send_response(code)
            for name, value in RULES.items():
                self.send_header(name, value)
            self.send_header('Content-Type', kind + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            if code != 200:                  # what it sent was not read, so start over
                self.send_header('Connection', 'close')
                self.close_connection = True
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == '/news':
                if self.allowed():
                    self.stream()
            elif self.allowed(needs_word=False):       # the page itself holds no secret
                folder = WEB
                if self.path in ROOM_FILES:
                    folder, (name, kind) = room_folder(), ROOM_FILES[self.path]
                    if not folder and name == 'room.js':       # the page then stays flat
                        return self.answer(200, b'export default null;', kind)
                    name = name if folder else None
                else:
                    name, kind = FILES.get(self.path, (None, 'text/plain'))
                if not name:
                    return self.answer(404, b'not here', kind)
                with open(os.path.join(folder, name), 'rb') as f:
                    self.answer(200, f.read(), kind)

        def stream(self):
            self.send_response(200)
            for name, value in RULES.items():
                self.send_header(name, value)
            self.send_header('Content-Type', 'application/x-ndjson')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            info = frame = 0                 # a page can come before the first news: it waits
            try:
                while not news.over:
                    lines, info, frame = news.after(info, frame)
                    self.wfile.write(('\n'.join(lines) + '\n').encode())
            except OSError:
                pass                         # the page was closed. The flight notices by itself

        def do_POST(self):
            if not self.allowed():
                return
            try:
                length = int(self.headers.get('Content-Length', ''))
                if not 0 <= length <= MOST_BYTES:
                    raise ValueError
                data = json.loads(self.rfile.read(length) or b'{}')
            except ValueError:
                return self.answer(400, b'{}')
            what = self.path.removeprefix('/do/')
            if what == 'drawn':
                if type(data) is not int:
                    return self.answer(400, b'{}')
            elif not isinstance(data, dict):
                return self.answer(400, b'{}')
            if what == 'preview':
                return self.preview(data)
            if what not in TO_THE_FLIGHT:
                return self.answer(404, b'{}')
            pass_on(what, data)
            self.answer(200, b'{}')

        def preview(self, data):
            if news.stage in ('flying', 'landing') or not isinstance(data.get('setup'), dict):
                return self.answer(409, b'{}')
            try:
                found = setups.preview(data['setup'], data.get('ranges') is True, real, quick)
            except (TypeError, ValueError, ArithmeticError, KeyError):
                return self.answer(400, b'{}')
            self.answer(200, json.dumps(found).encode())

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, *_):
            pass                             # a page that closed in the middle of something

    return Server((HERE, port), Handler)


def serve(pipe, word, port, real=False, quick=False):
    """The whole server process. Ends when the flight's process does."""
    for name in ('SIGINT', 'SIGHUP'):        # Ctrl+C and a closed Terminal are for the flight
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.SIG_IGN)
    news, sending = News(), threading.Lock()

    def pass_on(what, data):
        with sending:
            pipe.send((what, data))
    try:
        server = make_server(word, port, news, pass_on, real, quick)
    except OSError as why:
        pipe.send(('problem', str(why)))
        return
    pipe.send(('open', server.server_port))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        while True:
            news.add(*pipe.recv())
    except (EOFError, OSError):
        news.end()
