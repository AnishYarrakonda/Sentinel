"""Real time and real USB ports. The only file here that can reach hardware.

Opening the Arduino's port RESTARTS it, and the fans can jump to full speed
while it starts. So the fan power has to be off when this runs.
"""

import heapq
import select
import sys
import time

from rig.boards import StopNow, which_board


class RealTime:
    """The same after(), every() and run_for() as the pretend world, but real."""

    def __init__(self, on_typed=None):
        self._start_ns = time.monotonic_ns()
        self._coming_up, self._count = [], 0
        self.ports = []
        self.on_typed = on_typed        # called with every line a person types

    @property
    def now_us(self):
        return (time.monotonic_ns() - self._start_ns) // 1000

    def after(self, delay_us, action):
        self._count += 1
        heapq.heappush(self._coming_up, (self.now_us + max(0, round(delay_us)),
                                         self._count, action))

    def every(self, period_us, action):
        def again():
            action()
            self.after(period_us, again)
        self.after(period_us, again)

    def run_for(self, duration_us):
        end = self.now_us + duration_us
        while True:
            for port in self.ports:
                port.listen()
            if self.on_typed and select.select([sys.stdin], [], [], 0)[0]:
                text, listener = sys.stdin.readline(), self.on_typed
                if not text:            # the window was closed, so nobody can press stop
                    self.on_typed = None
                listener(text.strip() if text else 'q')
            while self._coming_up and self._coming_up[0][0] <= self.now_us:
                heapq.heappop(self._coming_up)[2]()
            if self.now_us >= end:
                return
            time.sleep(0.0005)


class SerialPort:
    """One USB cable. Hands over whole lines."""

    def __init__(self, device, baud):
        import serial                   # pyserial. Only needed with real boards
        self.device = device
        self.port = serial.Serial(device, baud, timeout=0, write_timeout=0.2)
        self.text = b''
        self.on_line = lambda line: None
        self.broken = None

    def send(self, line):
        self.port.write(line.encode() + b'\n')

    def listen(self):
        if self.broken:
            return
        try:
            self.text += self.port.read(4096)
        except Exception as why:        # the cable came out. The rig notices the silence
            self.broken = why
            return
        while b'\n' in self.text:
            line, self.text = self.text.split(b'\n', 1)
            line = line.decode('ascii', 'replace').strip()
            if line:
                self.on_line(line)

    def close(self):
        try:
            self.port.close()
        except Exception:
            pass


def connect(settings, rig, real_time, names):
    """Open every likely USB port, ask each board who it is, and attach it to the rig."""
    from serial.tools import list_ports
    ours = settings.get('arduino.usb_vendor_ids') + settings.get('picos.usb_vendor_ids')
    said = {}
    for info in list_ports.comports():
        if info.vid in ours:
            port = SerialPort(info.device, settings.get('arduino.baud'))
            said[port] = []
            port.on_line = said[port].append
            real_time.ports.append(port)
    real_time.run_for(settings.get('arduino.restart_s') * 1e6)
    for port in said:
        port.send('x')
        port.send('s')
    real_time.run_for(500_000)
    for port, lines in said.items():
        name = next(filter(None, map(which_board, lines)), None)
        if name is None:
            print('%s did not answer like one of our boards. Not using it. If it is a Pico, '
                  'check its board_number.txt.' % port.device)
        elif name in rig.boards:
            raise StopNow('two boards say they are the %s. Check board_number.txt' % name)
        else:
            rig.attach(name, port.send)
            port.on_line = lambda line, name=name: rig.heard(name, line)
            print('Found the %s on %s' % (name, port.device))
    missing = [name for name in names if name not in rig.boards]
    if missing:
        raise StopNow('did not find: ' + ', '.join(missing))
