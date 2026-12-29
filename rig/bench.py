"""Two small programs for the workbench. Follow rig/BENCH-CHECKLIST.md.

    python -m rig.bench console            type commands to the real boards
    python -m rig.bench one-fan R1C1       does 0 percent really stop this fan?
    add --pretend to either one to practice. Then nothing moves

Why not the Arduino Serial Monitor? The boards stop after 1 second of silence.
This program tells them 4 times a second that someone is still there.
"""

import argparse
import re

from shared.settings import load
from rig.boards import ARDUINO, Rig, StopNow, opening_ms
from rig.patterns import all_fans, fans_by_pico
from rig.wind_sensor import NOT_CONNECTED, make_sensor

HELP = """Type a command and press ENTER:
  f R1C1 30    one fan to 30 percent (Pico)
  o / c        flaps open / closed (Arduino)
  g 300        one gust of 300 ms, and it shows how long the flaps took to open
  s            status of every board
  w            show the wind sensor once a second. w again turns that off
  x or ENTER   STOP everything
  q            stop everything and quit"""


class Console:
    """Every line a person types comes in through typed()."""

    def __init__(self, rig, say=print):
        self.rig, self.settings, self.say = rig, rig.settings, say
        self.show_status = set()
        self.done = False
        self.wind_readings = None        # a list while a person wants to see the wind
        rig.on_line, rig.on_wind = self.heard, self.wind_heard
        rig.start_watching()

    def heard(self, board, line):
        if line.startswith('STATUS'):
            if board not in self.show_status:
                return                   # an answer to a hello, not to a person
            self.show_status.discard(board)
        self.say('%s: %s' % (board, line))
        if line.startswith('GUST,'):
            took = opening_ms(self.settings, [int(value) for value in line.split(',')[1:]])
            self.say('The switch never closed. This gust would be thrown out.' if took is None
                     else 'The flaps took %.1f ms to open. The plan allows %d.'
                     % (took, self.settings.get('limits.max_flap_opening_ms')))

    def wind(self):
        """Still air is measured with this: glass over the tip, wait until it stays the same."""
        if ARDUINO not in self.rig.boards:
            self.say('The Arduino is not connected.')
            return
        self.wind_readings = [] if self.wind_readings is None else None
        self.rig.tell(ARDUINO, 'w %d' % (self.wind_readings is not None))

    def wind_heard(self, device_us, out, temperature, arrival_us):
        if self.wind_readings is None:
            return
        self.wind_readings.append((out, temperature))
        if len(self.wind_readings) < self.settings.get('wind_sensor.readings_per_s'):
            return
        readings, self.wind_readings = self.wind_readings, []
        if any(NOT_CONNECTED in reading for reading in readings):
            self.say('Wind sensor: NOT CONNECTED on %s or %s.' % (
                self.settings.get('wind_sensor.pin_out'),
                self.settings.get('wind_sensor.pin_temperature')))
            return
        lowest, highest = min(out for out, _ in readings), max(out for out, _ in readings)
        out, temperature = (sum(column) / len(readings) for column in zip(*readings))
        if self.settings.is_unknown('wind_sensor.board_5v_v'):
            self.say('Wind sensor: OUT %.1f, TMP %.1f of 1023, OUT went from %d to %d. For volts, put board_5v_v in '
                     'settings.toml.' % (out, temperature, lowest, highest))
            return
        per_count = self.settings.get('wind_sensor.board_5v_v') / 1023
        text = 'Wind sensor: OUT %.3f V, TMP %.3f V' % (out * per_count, temperature * per_count)
        if (self.settings.get('wind_sensor.kind') != 'none'
                and not self.settings.is_unknown('wind_sensor.zero_wind_v')):
            speed, problem = make_sensor(self.settings).speed(out, temperature)
            text += ', NO WIND SPEED: ' + problem if problem else ', about %.2f m/s' % speed
        self.say(text + '. OUT went from %d to %d of 1023' % (lowest, highest))

    def stop(self):
        missing = self.rig.stop_everything()
        self.rig.stopping = False
        self.say('Stopped.' if not missing else
                 'DANGER: no answer from %s. TURN THE FAN POWER OFF.' % ', '.join(missing))

    def typed(self, text):
        words = text.split()
        if not words or words[0].lower() in ('x', 'q'):
            self.stop()
            self.done = bool(words) and words[0].lower() == 'q'
        elif words[0].lower() == 's':
            self.show_status = set(self.rig.boards)
        elif words[0].lower() == 'w':
            self.wind()
        elif words[0].lower() == 'f':
            self.fan(words[1:])
        elif words[0].lower() in ('o', 'c', 'g', 't'):
            if ARDUINO in self.rig.boards:
                self.rig.tell(ARDUINO, text)
            else:
                self.say('The Arduino is not connected.')
        else:
            self.say(HELP)

    def fan(self, words):
        """One fan. During the safety hold, only a few fans may be on at once."""
        hold = not self.settings.get('fans.full_wall_allowed')
        if len(words) == 1 and words[0].isdigit():      # all fans on the hubs, by the Arduino
            if hold and int(words[0]) > 0:
                self.say('SAFETY HOLD: this would turn on every fan that has power. Not sent.')
            elif ARDUINO in self.rig.boards:
                self.rig.tell(ARDUINO, 'f ' + words[0])
            return
        name = words[0].upper() if words else ''
        if len(words) != 2 or name not in all_fans(self.settings) or not re.fullmatch(
                r'\d{1,3}', words[1]) or int(words[1]) > 100:
            self.say('Type it like this: f R1C1 30')
            return
        others = sum(1 for fan, percent in self.rig.wanted.items() if percent and fan != name)
        if hold and int(words[1]) and others >= self.settings.get('fans.max_on_during_hold'):
            self.say('SAFETY HOLD: only %d fan at a time. Not sent.'
                     % self.settings.get('fans.max_on_during_hold'))
            return
        pico = next('pico %d' % n for n, fans in fans_by_pico(self.settings).items()
                    if name in fans)
        if pico not in self.rig.boards:
            self.say('%s runs this fan, and it is not connected.' % pico)
            return
        self.rig.wanted[name] = int(words[1])
        self.rig.tell(pico, 'f %s %s' % (name, words[1]))


def one_fan(rig, settings, fan, ask, say=print):
    """Run one fan, set it to 0 percent, and ask a person if it stopped."""
    percent, seconds = settings.get('fans.one_fan_check_percent'), settings.get('fans.one_fan_check_s')
    try:
        rig.start_watching()
        say('%s to %d percent for %d seconds.' % (fan, percent, seconds))
        rig.set_fans({fan: percent})
        rig.time.run_for(seconds * 1e6)
        say('Now 0 percent. Watch the blades for %d seconds.' % seconds)
        rig.set_fans({fan: 0})
        rig.time.run_for(seconds * 1e6)
    except StopNow as why:
        say('Stopped: %s' % why)
        return None
    finally:
        missing = rig.stop_everything()
        if missing:
            say('DANGER: no answer from %s. TURN THE FAN POWER OFF.' % ', '.join(missing))
    answer = ask('Did the blades stop completely? Type yes or no: ').strip().lower()
    if answer not in ('yes', 'no'):
        say('No clear answer, so nothing is decided. Do it again.')
        return None
    say('Put this in shared/settings.toml:  stops_at_zero = %s' % (
        'true' if answer == 'yes' else 'false'))
    return answer == 'yes'


def main(words=None):
    parser = argparse.ArgumentParser(description='Workbench programs for the fan wall.')
    parser.add_argument('what', choices=['console', 'one-fan'])
    parser.add_argument('fan', nargs='?', default='R1C1')
    parser.add_argument('--pretend', action='store_true', help='practice, nothing moves')
    args = parser.parse_args(words)
    settings, fan = load(), args.fan.upper()
    if fan not in all_fans(settings):
        parser.error('fans are named R1C1 to R5C7')

    if args.pretend:
        from rig.pretend import PretendRig, sim_settings
        rig = PretendRig(sim_settings(), strict=args.what == 'one-fan').rig
        print('PRETEND. Nothing moves.')
        if args.what == 'one-fan':
            one_fan(rig, rig.settings, fan, input)
            return
        console = Console(rig)
        print(HELP)
        while not console.done:
            console.typed(input('> '))
            rig.time.run_for(700_000)
        return

    from rig.real_ports import RealTime, connect
    from rig.run import person_says
    print('Opening the USB ports restarts the Arduino, and the fans can jump to full speed.')
    if not person_says('off', 'Is the FAN POWER OFF? Type off: '):
        raise SystemExit('Stopped. Turn the fan power off first.')
    time = RealTime()
    rig = Rig(settings, time, strict=args.what == 'one-fan')
    try:
        pico = next('pico %d' % n for n, fans in fans_by_pico(settings).items() if fan in fans)
        connect(settings, rig, time, [pico] if args.what == 'one-fan' else [])
        if not rig.boards:
            raise StopNow('no board found')
        print('Safety glasses on, a grown-up here, hands and hair away from fans and flaps.\n'
              'One person stands at the fan power switch.')
        if not person_says('go', 'Everyone clear? Type go: '):
            raise StopNow('nobody typed go')
        if args.what == 'one-fan':
            time.on_typed = rig.person_stops
            one_fan(rig, settings, fan, input)
        else:
            console = Console(rig)
            print(HELP)
            time.on_typed = console.typed
            while not console.done:
                time.run_for(100_000)
    except (StopNow, KeyboardInterrupt) as why:
        print('Stopped: %s' % (why or 'Ctrl-C'))
    finally:
        missing = rig.stop_everything()
        if missing:
            print('DANGER: no answer from %s. TURN THE FAN POWER OFF.' % ', '.join(missing))
        print('Turn the FAN POWER OFF now, before anyone unplugs a USB cable.')
        for port in time.ports:
            port.close()


if __name__ == '__main__':
    main()
