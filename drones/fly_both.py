# SENTINEL practice hover: checks both drones, then both hover and land together.
# Written with AI help (Claude, Dec 26-31, 2026). Practice only, not experiment data.
#
# The checks restart the drones by radio, so nobody has to walk over to them.
# Nothing flies until you type go. If something goes wrong, both drones land
# gently. ENTER or Ctrl+C once lands both gently. Either one a second time, at
# any moment after that, cuts the motors on both at once, so they drop. A drone
# that loses its radio can't hear any of this, so our app on the drone lands it
# by itself after 1 second. Nothing flies if a drone's app doesn't answer, and
# both land if an app stops answering in the air.
# Each drone has its own start spot, in [start_spots] in shared/settings.toml. Two
# drones don't even restart until a person has filled in both spots and confirmed them.
# Two drones also don't fly if either one hardly hears a base station, because then it
# can't really tell where it stands. If one loses both stations in the air for half a second,
# both land. That never cuts the motors, and it keeps landing if the stations come back.
# Everything printed is also saved in fly_both_log.txt next to this file, and
# each flight's readings are saved in fly_both_flights.csv.
#
#   python fly_both.py          full check (10 restarts), then fly
#   python fly_both.py quick    short check (1 restart), then fly

import csv
import itertools
import math
import os
import select
import signal
import sys
import threading
import time
from collections import deque

import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.log import LogConfig
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.crtp import radiodriver
from cflib.utils.power_switch import PowerSwitch

# This file runs by itself, so Python has to be told where our other folders are.
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from warning import packets  # noqa: E402

# ---- Settings you can change ----
DRONES = {
    'Drone 1': 'radio://0/80/2M/E7E7E7E7E8',
    'Drone 2': 'radio://0/80/2M/E7E7E7E7E9',
}
RESTARTS = 10       # how many restarts the Flow decks must pass
LISTEN_TIME = 15    # seconds both radios must stay connected before flying
HEIGHT = 0.5        # how high to hover, in meters (0.5 m is about 1.5 feet)
HOVER_TIME = 5      # how long to hover, in seconds
MIN_BATTERY = 4.1   # won't fly if a battery is below this many volts
MAX_DRIFT = 0.3     # land both if a drone drifts this far, in meters
MAX_HEIGHT = 1.0    # land both if a drone goes this high, in meters
LAND_SPEED = 0.25   # how fast to come down, in meters per second
# Landing isn't working if a drone gets this far, so cut that drone's motors.
CUT_DRIFT = 1.0     # meters
CUT_HEIGHT = 1.5    # meters
START_OFF = 0.2     # won't fly if a drone reads farther than this from its start spot, each way
MAX_WANDER = 0.1    # won't fly if position moves this much while sitting still
LOST_RADIO = 1.0    # a drone that hears nothing this long lands by itself, in seconds
APP_SILENT = 1.0    # land both if a landing app leaves us without an answer this long, in seconds
# ---------------------------------

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fly_both_log.txt')
FLIGHT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fly_both_flights.csv')
FLIPPED = 0b11100000   # the drone's own flags for tumbled, locked and crashed
ON_FLOOR = 0.07        # lower than this in a hover means it's on something, in meters
MARK = 'system.testLogParam'   # a spare test number; goes back to 0 on restart
# The angle each base station last gave. A new beam comes about 50 times a second.
ANGLES = ('lighthouse.rawAngle0xlh2', 'lighthouse.rawAngle1xlh2')
ANGLES_EVERY = 20      # ms
GO_QUIET = False       # only landing_test.py turns this on. See hover()

# "I'm still here", for our landing app on each drone (warning/drone_app/src/landing.c).
# It says how long to wait without hearing us, in ms, and how fast to land, in mm/s.
STILL_HERE = packets.STILL_HERE_LAYOUT.pack(
    packets.STILL_HERE, round(1000 * LOST_RADIO), round(1000 * LAND_SPEED))
STILL_HERE_EVERY = 0.2   # seconds
ANGLES_MISSING = 1.0     # land both if only the base station readings stop this long, in seconds
ALONE_EXTRA = 4          # landing.c may take up to 3.5 seconds longer than its height needs


class StopNow(Exception):
    pass


class Problem(Exception):
    pass


def say(text):
    print(text, flush=True)
    try:
        with open(LOG_FILE, 'a') as f:
            f.write(time.strftime('%H:%M:%S ') + text + '\n')
    except OSError:
        pass


# ---------- connecting and restarting ----------

def connect_once(address, limit=12):
    """Connect, but never wait longer than the limit."""
    scf = SyncCrazyflie(address, cf=Crazyflie(rw_cache='./cache'))
    worker = threading.Thread(target=lambda: try_open(scf), daemon=True)
    worker.start()
    end = time.time() + limit
    while time.time() < end:
        if scf.is_link_open() and scf.is_params_updated():
            scf.cf.link_statistics.stop()   # not needed, and it crashes on a drop
            return scf
        if not worker.is_alive() and not scf.is_link_open():
            break
        time.sleep(0.05)
    disconnect(scf)
    return None


def try_open(scf):
    try:
        scf.open_link()
    except Exception:
        pass


def connect(name, tries=3):
    for _ in range(tries):
        scf = connect_once(DRONES[name])
        if scf:
            return scf
        say('    (%s did not connect, trying again)' % name)
        time.sleep(1)
    raise Problem('%s is not answering. Is it on and charged?' % name)


def disconnect(scf):
    worker = threading.Thread(target=scf.cf.close_link, daemon=True)
    worker.start()
    worker.join(3)


def disconnect_all(drones):
    for scf in drones.values():
        disconnect(scf)
    drones.clear()


def restart_all():
    """Turn both drones off and on by radio."""
    for command in ('stm_power_down', 'stm_power_up'):
        for name, address in DRONES.items():
            for attempt in range(5):
                try:
                    switch = PowerSwitch(address)
                    getattr(switch, command)()
                    switch.close()
                    break
                except Exception:
                    if attempt == 4:
                        raise Problem('%s is not answering. Is it on and charged?' % name)
                    time.sleep(0.5)
        time.sleep(1.5)
    time.sleep(2.5)


def flow_deck_ok(scf):
    return int(get_param(scf, 'deck.bcFlow2')) == 1


def get_param(scf, which):
    try:
        return scf.cf.param.get_value(which)
    except KeyError:   # the values are wiped when a drone disconnects
        raise Problem('a drone lost radio connection during the checks')


def set_param(scf, which, value):
    try:
        scf.cf.param.set_value(which, value)
    except KeyError:
        raise Problem('a drone lost radio connection during the checks')


# ---------- start spots ----------

def start_spots():
    """Where each drone has to stand, and the smallest gap allowed between two drones.

    A spot is (x, y) in meters, the way the drone itself reads it: X 1 is zero. One drone
    alone starts on X 1. Two drones need their own spots, and a person has to confirm them.
    """
    if len(DRONES) == 1:
        return {name: (0.0, 0.0) for name in DRONES}, 0.0
    # Only two drones need this, and it needs Python 3.11.
    from shared.settings import SettingUnknown, load
    settings = load()
    try:
        spots = {name: settings.get('start_spots.' + name) for name in DRONES}
    except SettingUnknown as why:
        raise Problem(str(why))
    for name, spot in spots.items():
        if not (isinstance(spot, list) and len(spot) == 2
                and all(type(number) in (int, float) and math.isfinite(number)
                        for number in spot)):
            raise Problem('the start spot of %s has to be two numbers in meters, like [x, y]. '
                          'It is %r' % (name, spot))
    # The same rule as flight/room_check.py: both drones at their drift limit, with any
    # corner pointing at the other one, still have a little room left.
    size = math.hypot(settings.get('drone_body.width_m'), settings.get('drone_body.length_m'))
    gap = 2 * MAX_DRIFT + size + settings.get('flight_area.min_gap_between_drones_m')
    check_gap(spots, gap, 'the start spots in shared/settings.toml are')
    if settings.get('start_spots.confirmed') is not True:
        raise Problem('nobody has confirmed the start spots yet. A person checks them, then '
                      'sets start_spots.confirmed to true in shared/settings.toml')
    return spots, gap


def check_gap(places, gap, what):
    """Stop if any two drones are too close together, measured center to center."""
    for (one, a), (two, b) in itertools.combinations(places.items(), 2):
        apart = math.dist(a, b)
        if not apart >= gap - 1e-9:     # 'not (good)' also catches a broken number
            raise Problem('%s too close together: %s and %s are %.2f m apart, and need %.2f m'
                          % (what, one, two, apart, gap))


# ---------- checks before flying ----------

def check_flow_decks(count):
    say('Restarting both drones %d time(s) by radio to test the Flow decks.' % count)
    say('Stay away from them, the props may twitch.')
    passed = {name: 0 for name in DRONES}
    for number in range(1, count + 1):
        restart_all()
        words = []
        for name in DRONES:
            scf = connect(name)
            ok = flow_deck_ok(scf)
            disconnect(scf)
            passed[name] += ok
            words.append('%s %s' % (name, 'OK' if ok else 'FAIL'))
        say('  restart %d of %d: %s' % (number, count, ', '.join(words)))
    bad = ['%s passed only %d of %d' % (n, p, count) for n, p in passed.items() if p < count]
    if bad:
        raise Problem('Flow deck is not reliable: ' + ', '.join(bad))


def start_watching(scf, info):
    """Keep reading the drone's position and battery."""
    log = LogConfig(name='watch', period_in_ms=100)
    log.add_variable('stateEstimate.x', 'float')
    log.add_variable('stateEstimate.y', 'float')
    log.add_variable('stateEstimate.z', 'float')
    log.add_variable('pm.vbat', 'float')
    log.add_variable('range.zrange', 'uint16_t')
    log.add_variable('radio.rssi', 'uint8_t')
    log.add_variable('supervisor.info', 'uint16_t')
    info.update(silence=0.0, time=time.time(), got_data=False, rows=None,
                roll=0.0, pitch=0.0, app=None, app_doing=packets.OFF, app_time=0.0,
                told_time=0.0, asked_time=None, stations_lost=False)

    def save(_, data, __):
        now = time.time()
        info['silence'] = max(info['silence'], now - info['time'])
        info.update(x=data['stateEstimate.x'], y=data['stateEstimate.y'],
                    z=data['stateEstimate.z'], battery=data['pm.vbat'],
                    flags=int(data['supervisor.info']), time=now, got_data=True)
        record(info, now, data)

    scf.cf.log.add_config(log)
    log.data_received_cb.add_callback(save)
    log.start()

    def save_answer(data):
        """Our landing app answers every "still here" with its settings.

        Only the app itself can send this. The landing.doing reading below comes from
        the drone's own software, which keeps sending the last value if the app stops.
        """
        answer = packets.read_landing(bytes(data))
        if answer:
            info.update(app=answer, app_doing=answer[0], app_time=time.time(),
                        asked_time=None)

    scf.cf.appchannel.packet_received.add_callback(save_answer)

    # Extra readings, mostly used to work out what happened afterwards.
    extra = LogConfig(name='extra', period_in_ms=100)
    for which in ('stabilizer.roll', 'stabilizer.pitch', 'stabilizer.yaw'):
        extra.add_variable(which, 'float')
    for which in ('motion.deltaX', 'motion.deltaY'):
        extra.add_variable(which, 'int16_t')
    extra.add_variable('motion.squal', 'uint8_t')
    for which in ('motor.m1', 'motor.m2', 'motor.m3', 'motor.m4'):
        extra.add_variable(which, 'uint16_t')
    extra.add_variable('landing.doing', 'uint8_t')   # now it's full: 26 bytes is the most

    def save_extra(_, data, __):
        info.update(roll=data['stabilizer.roll'], pitch=data['stabilizer.pitch'],
                    app_doing=int(data['landing.doing']), app_time=time.time())
        record(info, time.time(), data)

    try:
        scf.cf.log.add_config(extra)
        extra.data_received_cb.add_callback(save_extra)
        extra.start()
    except (KeyError, AttributeError) as why:
        say('  (extra readings are off: %s)' % why)
    if len(DRONES) > 1:
        watch_stations(scf, info)


def watch_stations(scf, info):
    """Keep the newest base station angles, and notice when both stations are gone."""
    from flight.safety import TrackingWatch
    from shared.settings import load
    settings = load()
    info['listen_s'] = settings.get('flight.listen_s')
    limit_ms = settings.get('flight.land_if_tracking_lost_ms')    # the same one flight/ uses
    tracking = TrackingWatch(1000 * limit_ms)
    info['angles'] = deque(maxlen=round(1000 * info['listen_s'] / ANGLES_EVERY))
    info['angles_time'] = 0.0
    log = LogConfig(name='stations', period_in_ms=ANGLES_EVERY)
    for which in ANGLES:
        log.add_variable(which, 'float')

    def save_angles(drone_ms, data, __):
        angles = tuple(data[which] for which in ANGLES)
        info['angles'].append((1000 * drone_ms, angles))
        info['angles_time'] = time.time()
        # This goes by the drone's own clock, so a gap in our radio doesn't count. It stays
        # True until the next flight, even if the stations come back. See find_trouble().
        tracking.look(1000 * drone_ms, angles)
        if tracking.gone_ms(1000 * drone_ms) > limit_ms:
            info['stations_lost'] = True

    try:
        scf.cf.log.add_config(log)
        log.data_received_cb.add_callback(save_angles)
        log.start()
    except (KeyError, AttributeError) as why:    # station_problems() won't let it fly
        say('  (no base station readings: %s)' % why)


def station_problems(info):
    """Does this drone hear both base stations well enough?

    Returns (what stops a takeoff, what a person should only know about).
    The rule and its limits are the ones in flight/two_marks.py.
    """
    from flight import two_marks
    if time.time() - info['angles_time'] > 0.8:
        return ['not sending base station readings'], []
    watch = two_marks.StationWatch(1e6 * two_marks.LONGEST_BOTH_GONE_S, info['listen_s'])
    for drone_us, angles in list(info['angles']):
        watch.look(drone_us, angles)
    problems, careful = two_marks.weak_signal(watch)
    if watch.lost:       # the rule only counts gaps that are over, and this one isn't
        problems.append('both base stations are gone right now')
    return problems, careful


def record(info, now, data):
    rows = info['rows']
    if rows is not None:
        rows.extend((now, which, value) for which, value in data.items())


def save_flight(infos):
    """Add this flight's readings to the CSV file."""
    flight = time.strftime('%Y-%m-%d %H:%M:%S')
    try:
        new = not os.path.exists(FLIGHT_FILE)
        with open(FLIGHT_FILE, 'a', newline='') as f:
            out = csv.writer(f)
            if new:
                out.writerow(['flight', 'drone', 'seconds', 'reading', 'value'])
            for name, info in infos.items():
                for now, which, value in list(info['rows'] or []):
                    out.writerow([flight, name, '%.2f' % (now - info['began']), which, value])
                info['rows'] = None
    except OSError as why:
        say('  (could not save the readings: %s)' % why)


def quiet_drones(drones, infos):
    return [name for name in drones
            if not drones[name].is_link_open() or time.time() - infos[name]['time'] > 1]


def why_quiet(name, old):
    """Reconnect to see if the drone restarted or only lost signal."""
    disconnect(old)
    try:
        scf = connect(name)
    except Problem:
        return '%s went quiet and will not reconnect (it may have lost power)' % name
    marked = int(float(get_param(scf, MARK))) == 77
    disconnect(scf)
    if marked:
        return '%s lost radio signal, but it stayed on' % name
    return '%s RESTARTED BY ITSELF. Check its battery plug, do not fly it' % name


def connect_and_listen(drones, infos, spots, gap):
    """Connect to both and make sure both stay connected."""
    for name in DRONES:
        scf = connect(name)
        drones[name], infos[name] = scf, {'name': name, 'spot': spots[name], 'gap': gap}
        set_param(scf, MARK, '77')
        set_param(scf, 'commander.enHighLevel', '1')
        start_watching(scf, infos[name])
    say('Both connected. Listening for %d seconds...' % LISTEN_TIME)
    time.sleep(1)
    for info in infos.values():
        info['silence'] = 0.0
    end = time.time() + LISTEN_TIME
    while time.time() < end:
        quiet = quiet_drones(drones, infos)
        if quiet:
            raise Problem('. '.join(why_quiet(n, drones[n]) for n in quiet))
        time.sleep(0.1)
    say('  longest radio silence: ' + ', '.join(
        '%s %.2f s' % (n, i['silence']) for n, i in infos.items()))


def problems_before_flight(scf, info):
    """List anything wrong. An empty list means it's ready."""
    problems = []
    if not scf.is_link_open():
        return ['lost radio connection']
    if not flow_deck_ok(scf):
        problems.append('Flow deck not found')
    # Without this deck a drone always reads zero at the start, wherever it stands. That's
    # fine for one drone, but two could then be closer together than we think.
    if len(DRONES) > 1 and int(get_param(scf, 'deck.bcLighthouse4')) != 1:
        problems.append("Lighthouse deck not found, so it can't tell if it's on its start spot")
    if not info['got_data'] or time.time() - info['time'] > 0.8:
        return problems + ['not sending any readings']
    # Written as 'not (good)' so a broken reading (NaN) also counts as a problem.
    if not info['battery'] >= MIN_BATTERY:
        problems.append('battery too low (%.2f V)' % info['battery'])
    spot = (*info['spot'], 0.0)
    if not all(abs(info[axis] - at) <= START_OFF for axis, at in zip('xyz', spot)):
        problems.append('position is off. It reads x %.2f m, y %.2f m, height %.2f m, and its '
                        'start spot is x %.2f m, y %.2f m' % (
                            info['x'], info['y'], info['z'], *info['spot']))
    if len(DRONES) > 1:
        weak, careful = station_problems(info)
        problems += weak
        for text in careful:
            say('  CAREFUL: %s: %s' % (info['name'], text))
    return problems


def check_landing_apps(drones, infos):
    """Make sure our landing app answers on every drone, with the settings we asked for."""
    for info in infos.values():
        info['app'] = None

    def missing():
        return [name for name, info in infos.items()
                if info['app'] != (packets.WATCHING, *packets.STILL_HERE_LAYOUT.unpack(
                    STILL_HERE)[1:])]

    end = time.time() + 2
    while missing() and time.time() < end:
        for name, scf in drones.items():
            say_still_here(scf, infos[name])
        time.sleep(0.05)
    if missing():
        raise Problem('no good answer from our landing app on %s. Without it, a drone that '
                      'loses its radio just keeps hovering. See warning/drone_app/README.md'
                      % ' and '.join(missing()))


def zero_position(drones, infos):
    """Set both positions back to zero and check they hold still.

    The position can wander while a drone sits on the floor, so this also
    runs right before takeoff.
    """
    quiet = quiet_drones(drones, infos)
    if quiet:
        raise Problem('. '.join(why_quiet(n, drones[n]) for n in quiet))
    for value in ('1', '0'):
        for scf in drones.values():
            set_param(scf, 'kalman.resetEstimation', value)
        time.sleep(0.1)
    time.sleep(2)
    quiet = quiet_drones(drones, infos)
    if quiet:
        raise Problem('. '.join(why_quiet(n, drones[n]) for n in quiet))

    seen = {name: [] for name in drones}
    end = time.time() + 1
    while time.time() < end:
        for name, info in infos.items():
            if info['got_data']:
                seen[name].append((info['x'], info['y']))
        time.sleep(0.1)

    bad = []
    for name, scf in drones.items():
        info = infos[name]
        problems = problems_before_flight(scf, info)
        if seen[name]:
            moved = max(max(axis) - min(axis) for axis in zip(*seen[name]))
            if not moved <= MAX_WANDER:
                problems.append('position is wandering (%.2f m in 1 second)' % moved)
            info['start_x'], info['start_y'] = info['x'], info['y']
        if problems:
            bad.append('%s: %s' % (name, ', '.join(problems)))
    if bad:
        raise Problem('. '.join(bad))
    # Both can be near their spots and still lean toward each other, so check the real gap too.
    check_gap({name: (info['start_x'], info['start_y']) for name, info in infos.items()},
              max(info['gap'] for info in infos.values()), 'the drones are')
    check_landing_apps(drones, infos)


def get_ready(drones, infos, restarts):
    """Restart, connect, listen and check. Tries 3 times by itself."""
    spots, gap = start_spots()       # first, because a restart can twitch the props
    say('Start spots, in meters from X 1: ' + ', '.join(
        '%s at x %.2f, y %.2f' % (name, *spot) for name, spot in spots.items()))
    for attempt in range(1, 4):
        try:
            disconnect_all(drones)
            infos.clear()
            if restarts > 1:
                check_flow_decks(restarts)
                restarts = 1
            else:
                restart_all()
            connect_and_listen(drones, infos, spots, gap)
            zero_position(drones, infos)
            return
        except Problem as why:
            say('  problem: %s' % why)
            text = str(why)
            if ('not reliable' in text or 'BY ITSELF' in text or 'too low' in text
                    or attempt == 3):
                raise
            say('  trying again by itself (%d of 3)...' % (attempt + 1))


# ---------- flying ----------

# Each drone is always doing one of these:
#   waiting   on the floor, not taken off yet
#   flying    taking off or hovering
#   landing   the normal gentle landing, holding its spot
#   level     coming down gently but only staying level, because it doesn't know
#             where it is sideways. It can slide a bit.
#   alone     our app on the drone is landing it, or has to, because it can't hear
#             us. We only wait, because cutting its motors now would drop it.
#   down      told to stop its motors after a landing
#   off       motors cut
# When something goes wrong it only moves down this list. steer() has one exception.
STEPS = {'waiting': 0, 'flying': 0, 'landing': 1, 'level': 2, 'alone': 3, 'down': 4, 'off': 4}
FIXES = {
    'landing': 'Landing both.',
    'level': 'It will come down level and may slide. Landing both.',
    'alone': 'It should land by itself. Stay clear. Landing the other one.',
    'off': 'Its motors go off. Landing the other one.',
}


def send(scf, command, *values):
    """Send a command, but never get stuck on a drone that can't hear us.

    cflib waits up to 2 seconds if the last message to a drone hasn't gone
    through. That would leave the other drone alone for more than 1 second, and
    it would start landing by itself. So if the last message is still stuck, skip it.
    """
    end = time.time() + 0.05
    while True:
        link = scf.cf.link
        if link is None:
            return False
        if not link.out_queue.full():
            command(*values)
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


def say_still_here(scf, info):
    """Tell our app on the drone that we're still here, 5 times a second.

    If these stop for 1 second in the air, the app lands the drone.
    """
    now = time.time()
    if now - info['told_time'] >= STILL_HERE_EVERY:
        if send(scf, scf.cf.appchannel.send_packet, STILL_HERE):
            info['told_time'] = now
            if info['asked_time'] is None:      # the first one it hasn't answered yet
                info['asked_time'] = now


def app_says(info):
    """What the landing app is doing, or None if we haven't heard that lately."""
    return info['app_doing'] if time.time() - info['app_time'] <= 0.8 else None


def app_silent(info):
    """True if the app has left our "still here" messages unanswered for too long.

    It counts from the first one without an answer. So if our own program got stuck
    and asked nothing for a while, that isn't blamed on the app.
    """
    asked = info['asked_time']
    return asked is not None and time.time() - asked > APP_SILENT


def leave_alone(info):
    """Wait for the drone to land by itself, for the longest time that can take."""
    height = info['z'] if math.isfinite(info['z']) else CUT_HEIGHT
    info.update(doing='alone', alone=True, alone_until=time.time() + LOST_RADIO + ALONE_EXTRA
                + max(height, 0.0) / LAND_SPEED)


def find_trouble(scf, info):
    """Returns (what is wrong, what that drone should do), or None if it's fine."""
    if not scf.is_link_open():
        return "lost its radio link, so it can't hear us, not even ENTER", 'alone'
    if time.time() - info['time'] > 0.8:
        return 'stopped sending readings', 'landing'
    app = app_says(info)
    if app in (packets.STOPPED, packets.LOCKED):     # it also sets the drone's locked flag
        return 'did not hear us for a while, so it landed by itself', 'alone'
    if info['flags'] & FLIPPED:
        return 'flipped or crashed', 'off'
    # The drone needs its height and tilt to land at all.
    if not all(math.isfinite(info[which]) for which in ('z', 'roll', 'pitch')):
        return 'does not know its height or tilt', 'off'
    if info['z'] > CUT_HEIGHT:
        return 'kept going up', 'off'
    # From here on the app decides, not us. It ignores our flying commands now.
    if app == packets.LANDING:
        return 'did not hear us for a while, so it is landing by itself', 'alone'
    if info['doing'] == 'flying' and info['top'] > HEIGHT / 2 and info['z'] < ON_FLOOR:
        return 'is on the floor with its motors on', 'off'
    drift = math.hypot(info['x'] - info['start_x'], info['y'] - info['start_y'])
    # With a broken sideways position, a normal landing makes the drone tilt
    # hard to one side. Staying level doesn't use that position.
    if not math.isfinite(drift):
        return 'does not know its sideways position', 'level'
    # Its position may be wrong now, and can jump when the stations come back. So this is
    # above the drift rules: a wrong position must not cut the motors or make it tilt.
    if info['stations_lost']:
        return 'lost both base stations', 'level'
    if drift > CUT_DRIFT:
        return 'kept drifting away', 'off'
    if drift > MAX_DRIFT:
        return 'drifted too far', 'landing'
    if info['z'] > MAX_HEIGHT:
        return 'went too high', 'landing'
    # It still flies fine, but nothing would land it if it lost its radio now.
    if app_silent(info):
        return 'has a landing app that stopped answering', 'landing'
    # Only with two drones. If everything stopped, the check at the top lands it sooner.
    if info['time'] - info.get('angles_time', info['time']) > ANGLES_MISSING:
        return 'stopped sending base station readings', 'landing'
    return None


def check(name, scf, info):
    """Look for trouble with one drone, say it once, and act on it."""
    if info['doing'] in ('down', 'off'):
        return
    if math.isfinite(info['z']):
        info['top'] = max(info['top'], info['z'])
    drift = math.hypot(info['x'] - info['start_x'], info['y'] - info['start_y'])
    info['far'] = max(info['far'], drift)
    info['low'] = min(info['low'], info['battery'])

    trouble = find_trouble(scf, info)
    if not trouble:
        return
    what, fix = trouble
    if fix == 'alone' == info['doing'] and scf.is_link_open():
        return                       # we know, and it's landing
    if what not in info['problems']:
        info['problems'].append(what)
        say('PROBLEM: %s %s (x %+.2f m, y %+.2f m, height %.2f m). %s' % (
            name, what, info['x'] - info['start_x'], info['y'] - info['start_y'],
            info['z'], FIXES[fix]))
    if STEPS[fix] <= STEPS[info['doing']]:
        return
    if info['doing'] == 'waiting':   # it never took off
        fix = 'off'
    if fix == 'landing':
        info['want_down'] = True     # steer() lands it
    elif fix == 'level':
        height = max(info['z'], 0.0)
        info.update(doing='level', level_from=height, level_began=time.time(),
                    down_at=time.time() + landing_time(height))
    elif fix == 'alone':
        leave_alone(info)
    else:
        cut_motors({name: scf}, tries=2)
        info['doing'] = 'off'


def landing_time(height):
    """Seconds to come down, plus half a second to settle."""
    if not math.isfinite(height):
        height = HEIGHT
    return min(max(height, HEIGHT), CUT_HEIGHT) / LAND_SPEED + 0.5


def steer(scf, info):
    """Send one drone what it needs right now."""
    # A drone that's down still has to hear this. For 2 seconds after its motors stop
    # it counts as flying, and the app could start them again to land it.
    if info['doing'] != 'off' and not info['quiet']:
        say_still_here(scf, info)
    if info['doing'] in ('down', 'off'):
        return
    now = time.time()
    if info['doing'] == 'alone':
        app = app_says(info)
        if app in (packets.STOPPED, packets.LOCKED):
            info['doing'] = 'down'
        elif now > info['alone_until']:
            if app != packets.LANDING and now - info['time'] <= 0.8 and info['z'] > 0.1:
                # We hear it, and it's still up. So land it ourselves. This is the one
                # time a drone moves back up the list, because a cut would drop it.
                info['problems'].append('did not land by itself')
                say('PROBLEM: it did not land by itself, so we are landing it.')
                info.update(doing='flying', want_down=True, quiet=False)
            else:
                info['doing'] = 'down'
        return
    if info['doing'] == 'flying' and info['want_down']:
        seconds = landing_time(info['z'])
        if send(scf, scf.cf.high_level_commander.land, 0.0, seconds - 0.5):
            info.update(doing='landing', down_at=now + seconds)
        else:   # keep trying, but not forever
            info.setdefault('give_up_at', now + 3)
            if now > info['give_up_at']:
                leave_alone(info)
    elif info['doing'] == 'level' and now < info['down_at']:
        height = max(info['level_from'] - LAND_SPEED * (now - info['level_began']), 0.0)
        send(scf, scf.cf.commander.send_zdistance_setpoint, 0, 0, 0, height)
    elif info['doing'] in ('landing', 'level') and now >= info['down_at']:
        stop = (scf.cf.high_level_commander.stop if info['doing'] == 'landing'
                else scf.cf.commander.send_stop_setpoint)
        if send(scf, stop) or now > info['down_at'] + 3:
            # If it went quiet, maybe it never heard us and is landing by itself. The
            # app ignores the stop above, but not the lock that comes after "down".
            if app_says(info) == packets.WATCHING and now - info['time'] <= 0.8:
                info['doing'] = 'down'
            else:
                leave_alone(info)


def typed():
    """What was typed. Empty means the keyboard is gone.

    This skips Python's own reading. That can put a second ENTER aside, where
    select() doesn't see it, and then the motors wouldn't be cut.
    """
    try:
        return os.read(sys.stdin.fileno(), 1000).decode(errors='replace')
    except OSError:                # the Terminal window went away
        return ''


def watch_keyboard(keys):
    """Wait up to 0.1 s for a key. ENTER and Ctrl+C count together.

    The first one lands, the second one cuts the motors.
    """
    ready = select.select([sys.stdin], [], [], 0.1)[0]
    count_presses(keys)              # Ctrl+C doesn't come through the keyboard's text
    if not ready:
        return
    text = typed()
    if not text:
        if not keys['gone']:
            keys['gone'] = True
            say('PROBLEM: the keyboard is gone. Landing both.')
        time.sleep(0.1)
        return                     # Ctrl+D looks the same, so keep listening for ENTER
    keys['enters'] += text.count('\n')
    count_presses(keys)


def count_presses(keys):
    pressed = keys['enters'] + keys['ctrl_c']
    if pressed >= 2:
        raise StopNow('You pressed ENTER or Ctrl+C twice')
    if pressed and not keys['said']:
        keys['said'] = True
        say('You pressed %s. Landing both. Press it again to cut the motors.'
            % ('ENTER' if keys['enters'] else 'Ctrl+C'))


def look_after(drones, infos, keys, finished):
    """Fly both drones until finished() is true. A second press always cuts the motors."""
    while not finished():
        for name, scf in drones.items():
            steer(scf, infos[name])
        watch_keyboard(keys)
        for name, scf in drones.items():
            check(name, scf, infos[name])


def cut_motors(drones, tries=5):
    for _ in range(tries):
        for scf in drones.values():
            try:
                send(scf, scf.cf.supervisor.send_emergency_stop)
            except Exception:
                pass
        time.sleep(0.05)


def fly(drones, infos):
    """Hover and land. Returns True only if nothing went wrong."""
    keys = {'enters': 0, 'ctrl_c': 0, 'said': False, 'gone': False}

    def pressed_ctrl_c(*_):          # only counts it, so nothing gets interrupted halfway
        keys['ctrl_c'] += 1

    before = signal.signal(signal.SIGINT, pressed_ctrl_c)
    try:
        return hover(drones, infos, keys) and not keys['ctrl_c']
    finally:
        signal.signal(signal.SIGINT, before)


def hover(drones, infos, keys):
    for info in infos.values():
        info.update(far=0.0, top=0.0, low=info['battery'], began=time.time(), rows=[],
                    doing='waiting', want_down=False, problems=[], quiet=False, alone=False,
                    app=None, told_time=0.0, asked_time=None,     # ask the app again now
                    stations_lost=False)
        info.pop('give_up_at', None)

    def trouble():
        return (keys['enters'] or keys['ctrl_c'] or keys['gone']
                or any(info['problems'] for info in infos.values()))

    def wait(seconds):
        end = time.time() + seconds
        look_after(drones, infos, keys, lambda: trouble() or time.time() >= end)

    try:
        say('TAKING OFF! ENTER or Ctrl+C once: land. Twice: cut the motors (they drop). '
            "Don't hold it down.")
        wait(0.3)
        for name, info in infos.items():
            if not trouble() and (info['app'] or [None])[0] != packets.WATCHING:
                info['problems'].append('landing app is not watching')
                say('PROBLEM: our landing app on %s is not answering. Not taking off.' % name)
        if not trouble():
            for name, scf in drones.items():
                if send(scf, scf.cf.high_level_commander.takeoff, HEIGHT, 1.5):
                    infos[name]['doing'] = 'flying'
                else:
                    infos[name]['problems'].append('did not hear the takeoff command')
                    say('PROBLEM: %s did not hear the takeoff command.' % name)
            wait(1.5 + HOVER_TIME)
            if GO_QUIET and not trouble():
                say('Going quiet now, so the landing app should take over after 1 second. '
                    'ENTER twice still cuts the motors.')
                for info in infos.values():
                    info.update(quiet=True, asked_time=None)   # no more answers to wait for
                    leave_alone(info)

        say('Landing...')
        for info in infos.values():
            info['want_down'] = True
            if info['doing'] == 'waiting':   # it never took off
                info['doing'] = 'off'
        look_after(drones, infos, keys,
                   lambda: all(info['doing'] in ('down', 'off') for info in infos.values()))
        # Lock the motors, so they can't spin while someone picks a drone up.
        cut_motors(drones)
        if not trouble():
            say('DONE! Both landed.')
            return True
        endings = []
        for name, info in infos.items():
            ending = 'landed' if info['doing'] == 'down' else 'motors off'
            if info['alone']:
                ending = 'should be down, but we lost touch, so look at it before you go near it'
            elif time.time() - info['time'] > 0.8:
                ending = 'is not answering, so look at it before you go near it'
            endings.append('%s %s' % (name, ending))
        say('STOPPED EARLY: ' + ', '.join(endings))
        return False
    except BaseException as why:
        cut_motors(drones)
        say('MOTORS CUT: %s' % (str(why) or type(why).__name__))
        if not isinstance(why, StopNow):
            raise
        return False
    finally:
        for name, info in infos.items():
            say('  %s: highest %.2f m, farthest drift %.2f m, lowest battery %.2f V'
                % (name, info['top'], info['far'], info['low']))
        save_flight(infos)


def ask_to_fly(drones, infos):
    """Wait for go. Raises Problem if a drone drops off while waiting."""
    while select.select([sys.stdin], [], [], 0)[0]:   # forget old key presses
        if not sys.stdin.readline():
            return False
    say('Both ready: ' + ', '.join('%s %.2f V' % (n, i['battery']) for n, i in infos.items()))
    print('Both upright, everyone clear, glasses on? Type go (or q to quit): ', end='', flush=True)
    while True:
        if select.select([sys.stdin], [], [], 0.2)[0]:
            answer = sys.stdin.readline().strip().lower()
            if answer == 'go':
                return True
            return False
        quiet = quiet_drones(drones, infos)
        if quiet:
            print()
            raise Problem('. '.join(why_quiet(n, drones[n]) for n in quiet))


def main():
    quick = 'quick' in sys.argv[1:]
    restarts = 1 if quick else RESTARTS
    cflib.crtp.init_drivers()
    # Ride out short radio blips. A real loss is still caught in flight: the
    # script lands both after 0.8 s with no readings, and a drone that hears
    # nothing for 1 s lands by itself.
    radiodriver.set_retries_before_disconnect(500)
    drones, infos = {}, {}
    say('===== %s =====' % time.strftime('%b %d %Y, %H:%M'))
    drops = 0
    try:
        while True:
            get_ready(drones, infos, restarts)
            restarts = 1
            try:
                if not ask_to_fly(drones, infos):
                    say('Okay, stopping here.')
                    return
                say('Hold on 3 seconds...')
                zero_position(drones, infos)
            except Problem as why:
                drops += 1
                say('  problem: %s' % why)
                if 'BY ITSELF' in str(why) or drops >= 3:
                    raise
                say('  Not flying. Getting ready again by itself...')
                continue
            if not fly(drones, infos):
                # Getting ready again restarts the drones, and the props may
                # twitch while someone is picking one up. So stop here.
                say('Stopping here. Check both drones, then run this again.')
                return
            say('Getting ready for another one. Type q when it asks if you are finished.')
    except Problem as why:
        say('STOPPED, NOTHING WILL FLY: %s' % why)
    except KeyboardInterrupt:
        say('Stopped.')
    except Exception as why:
        say('STOPPED, NOTHING WILL FLY: script error %s: %s' % (type(why).__name__, why))
        raise
    finally:
        disconnect_all(drones)


if __name__ == '__main__':
    main()
