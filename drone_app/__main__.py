"""The drone control app. Pretend drones, unless you start it with --real.

    python -m drone_app              pretend drones. It never loads the radio code
    python -m drone_app --real       one real drone. People only, never an AI
    python -m drone_app --no-browser prints the address instead of opening the page

In the air, ENTER or Ctrl+C in this Terminal window works like the LAND button: once lands,
a second time cuts the motors. On the ground, Ctrl+C closes the app.
"""

import argparse
import collections
import multiprocessing
import secrets
import signal
import threading
import webbrowser

from drone_app.pilot import Pilot
from drone_app.server import HERE, serve
from flight.fly_path import Keyboard, say
from shared.settings import load


class Sender:
    """Sends news to the web server from its own thread, so the flight never waits for it."""

    def __init__(self, pipe):
        self.pipe, self.ready = pipe, threading.Condition()
        self.info, self.frames = None, collections.deque(maxlen=5)
        threading.Thread(target=self._send, daemon=True).start()

    def __call__(self, kind, data):
        with self.ready:
            if kind == 'info':
                self.info = data
            else:
                self.frames.append(data)
            self.ready.notify()

    def _send(self):
        while True:
            with self.ready:
                self.ready.wait_for(lambda: self.info or self.frames)
                info, self.info = self.info, None
                frames = list(self.frames)
                self.frames.clear()
            try:
                if info:
                    self.pipe.send(('info', info))
                for frame in frames:
                    self.pipe.send(('frame', frame))
            except OSError:
                return


def listen(pipe, pilot):
    try:
        while True:
            pilot.hear(*pipe.recv())
    except (EOFError, OSError):
        pilot.link_gone = True               # in the air it lands, because no page answers


def main(words=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--real', action='store_true', help='one real drone, over the Crazyradio')
    parser.add_argument('--like-real', action='store_true',
                        help='a pretend drone as slow as the real one is allowed to be')
    parser.add_argument('--no-browser', action='store_true', help='only print the address')
    parser.add_argument('--port', type=int, help='instead of drone_app.port')
    parser.add_argument('--out', default='flight_logs', help='folder for the logs')
    args = parser.parse_args(words)
    settings, quick = load(), not (args.real or args.like_real)
    port = settings.get('drone_app.port') if args.port is None else args.port
    radio = None
    if args.real:
        from drone_app.real import Radio
        try:
            radio = Radio()
        except ImportError as why:
            say('The radio code is missing (%s). Start it like this:' % why)
            say('  uv run --python 3.12 --with-requirements requirements.txt python -m drone_app --real')
            return 1
        say('SENTINEL drone control. REAL DRONE. Practice only, never data. Fan wall unpowered, '
            'supervisor here, safety glasses on.')
        on = settings.get('drone_app.real_flights_allowed') is True
        say('Real flights are switched %s in shared/settings.toml.%s' % (
            'ON' if on else 'off', '' if on else ' You can still connect and run the checks.'))
    else:
        say('SENTINEL drone control. PRETEND DRONES: nothing real can move.%s' % (
            ' They fly faster than a real one may. Add --like-real for its limits.' if quick else ''))

    if hasattr(signal, 'SIGHUP'):            # a closed window should land, not drop
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    context = multiprocessing.get_context('spawn')
    ours, theirs = context.Pipe()
    word = secrets.token_urlsafe(24)
    server = context.Process(target=serve, args=(theirs, word, port, args.real, quick), daemon=True)
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)     # the server starts out ignoring it
    server.start()
    signal.signal(signal.SIGINT, before)
    theirs.close()
    pilot = None
    try:
        kind, answer = ours.recv()
        if kind == 'problem':
            say("Can't open port %d (%s). Is the app already running?" % (port, answer))
            return 1
        pilot = Pilot(Sender(ours), Keyboard(), args.out, radio=radio, quick=quick)
        threading.Thread(target=listen, args=(ours, pilot), daemon=True).start()
        address = 'http://%s:%d/#%s' % (HERE, answer, word)
        say('The page is at %s' % address)
        say('Keep this window open. In the air, ENTER here lands too. Ctrl+C on the ground closes it.')
        if not args.no_browser:
            webbrowser.open(address)
        pilot.work()
        say('The Terminal window or the page server is gone, so the app closed.')
    except EOFError:
        say("The page server didn't start.")
        return 1
    except KeyboardInterrupt:
        say('\nClosed.')
    finally:
        if pilot:
            pilot.disconnect()               # only ever on the floor: a flight ends first
        server.terminate()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
