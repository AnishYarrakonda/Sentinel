# SENTINEL battery comparison: do our two kinds of battery fly the same?
# Written with AI help (Claude, Dec 28, 2026). Practice only, not experiment data.
#
# Uses Drone 1 only. Each run is one 10 second hover, and it never takes off
# until you type go. It uses the checks and safety rules in fly_both.py, which
# has to be in the same folder. In the air, ENTER or Ctrl+C once lands the
# drone gently. Either one a second time cuts the motors and it drops. Don't hold
# them down.
#
#   python battery_test.py B1        fly once with black sleeve battery 1
#   python battery_test.py W1        fly once with white plug battery 1
#   python battery_test.py results   compare the two kinds (no radio, no flying)
#
# How we decide, picked before any flight: a measure counts as different only
# if all 4 flights of one kind are higher than all 4 flights of the other.

import csv
import math
import os
import re
import sys
import time

import cflib.crtp
from cflib.crtp import radiodriver

import fly_both

HOVER_TIME = 10          # seconds
STEADY = (3.0, 11.0)     # the part of the flight we measure, after the climb
FLIGHTS_NEEDED = 4       # good flights of each kind
ORDER = 'B1 W1 W2 B2, charge all four, then W2 B1 B2 W1'
KINDS = {'B': 'black sleeve', 'W': 'white plug'}
MEASURES = {             # column: (what it means, unit)
    'motor_volts': ('Push needed to hover (more = heavier)', 'V'),
    'volts_lost': ('Voltage lost while hovering (more = weaker battery)', 'V'),
    'landed_cm': ('Distance from the start mark (more = drifts more)', 'cm'),
}
COLUMNS = ['flight', 'battery', 'finished', 'start_volts', *MEASURES]

FOLDER = os.path.dirname(os.path.abspath(__file__))
RESULTS_FILE = os.path.join(FOLDER, 'battery_test_results.csv')
READINGS_FILE = os.path.join(FOLDER, 'battery_test_readings.csv')
LOG_FILE = os.path.join(FOLDER, 'battery_test_log.txt')


def average(values):
    return sum(values) / len(values) if values else math.nan


def measure_last_flight():
    """Read the newest flight back from the file and work out its numbers."""
    with open(READINGS_FILE, newline='') as f:
        rows = list(csv.DictReader(f))
    flight = rows[-1]['flight']
    rows = [(float(r['seconds']), r['reading'], float(r['value']))
            for r in rows if r['flight'] == flight]
    first, last = STEADY
    motors = average([v for s, which, v in rows
                      if which.startswith('motor.') and first <= s <= last])
    volts = average([v for s, which, v in rows if which == 'pm.vbat' and first <= s <= last])
    # The motors aren't running yet in the first 0.3 seconds.
    start = average([v for s, which, v in rows if which == 'pm.vbat' and s < 0.3])
    # A motor command is a share of the battery's voltage, from 0 to 65535.
    # Multiplying them gives the volts the motors really got, so a fuller
    # battery doesn't look like a lighter drone.
    return {'flight': flight, 'start_volts': start,
            'motor_volts': motors / 65535 * volts, 'volts_lost': start - volts}


def ask_distance():
    while True:
        print('Props stopped? DON\'T MOVE THE DRONE YET. Measure from the start mark to the '
              'middle of the drone, in cm: ', end='', flush=True)
        line = sys.stdin.readline()
        try:
            distance = float(line.strip().lower().removesuffix('cm'))
            if 0 <= distance < 1000:
                return distance
        except ValueError:
            pass
        if not line:             # the keyboard closed
            return math.nan
        print('Type just the number, like 12.5')


def save_result(result):
    new = not os.path.exists(RESULTS_FILE)
    with open(RESULTS_FILE, 'a', newline='') as f:
        out = csv.DictWriter(f, COLUMNS)
        if new:
            out.writeheader()
        out.writerow({which: round(value, 4) if isinstance(value, float) else value
                      for which, value in result.items()})


def fly_once(battery):
    fly_both.DRONES = {'Drone 1': fly_both.DRONES['Drone 1']}
    fly_both.HOVER_TIME = HOVER_TIME
    fly_both.FLIGHT_FILE, fly_both.LOG_FILE = READINGS_FILE, LOG_FILE
    say = fly_both.say
    say('===== %s, battery %s =====' % (time.strftime('%b %d %Y, %H:%M'), battery))
    say('Only Drone 1 flies. Some messages below still say "both".')
    cflib.crtp.init_drivers()
    radiodriver.set_retries_before_disconnect(500)
    drones, infos = {}, {}
    try:
        fly_both.get_ready(drones, infos, 1)
        if not fly_both.ask_to_fly(drones, infos):
            say('Okay, stopping here.')
            return
        say('Hold on 3 seconds...')
        fly_both.zero_position(drones, infos)
        finished = fly_both.fly(drones, infos)
        # Lock the motors, because someone is about to reach for the drone.
        fly_both.cut_motors(drones)
    except fly_both.Problem as why:
        say('STOPPED, NOTHING WILL FLY: %s' % why)
        return
    finally:
        fly_both.disconnect_all(drones)
    result = {'battery': battery, 'finished': 'yes' if finished else 'no',
              **measure_last_flight(), 'landed_cm': ask_distance()}
    save_result(result)
    say('Saved. %s' % ', '.join('%s %s' % (w, result[w]) if isinstance(result[w], str)
                                else '%s %.3f' % (w, result[w]) for w in COLUMNS[1:]))
    say('Unplug the battery now.')


def compare(black, white):
    """Say if one kind is always higher than the other."""
    if len(black) < FLIGHTS_NEEDED or len(white) < FLIGHTS_NEEDED:
        return 'NOT ENOUGH FLIGHTS'
    if min(black) > max(white):
        return 'DIFFERENT: black sleeve is always higher'
    if min(white) > max(black):
        return 'DIFFERENT: white plug is always higher'
    return 'no clear difference'


def show_results():
    try:
        with open(RESULTS_FILE, newline='') as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        print('No flights saved yet.')
        return
    for kind, name in KINDS.items():
        mine = [r for r in rows if r['battery'][0] == kind]
        print('%s: %d finished, %d stopped early' % (
            name, sum(r['finished'] == 'yes' for r in mine),
            sum(r['finished'] != 'yes' for r in mine)))
    print('Flights that stopped early are left out below. If one kind stops early '
          'more, that matters too.')
    for which, (meaning, unit) in MEASURES.items():
        values = {kind: [float(r[which]) for r in rows
                         if r['battery'][0] == kind and r['finished'] == 'yes'
                         and math.isfinite(float(r[which]))] for kind in KINDS}
        print('\n%s\n  %s' % (meaning, compare(values['B'], values['W'])))
        for kind, name in KINDS.items():
            print('  %-13s %s %s' % (name + ':', '  '.join('%.3f' % v for v in values[kind]),
                                     unit))


def main():
    asked = sys.argv[1] if len(sys.argv) == 2 else ''
    if asked.lower() == 'results':
        show_results()
    elif re.fullmatch('[BW][1-9]', asked.upper()):
        fly_once(asked.upper())
    else:
        print('Add the battery you plugged in, like B1 or W2, or the word results.\n'
              'Order: ' + ORDER)


if __name__ == '__main__':
    main()
