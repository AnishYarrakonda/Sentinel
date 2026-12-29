# SENTINEL practice hover: checks both drones, then both hover and land together.
# Written with AI help (Claude, Dec 26-27, 2026). Practice only, not experiment data.
#
# The checks restart the drones by radio, so nobody has to walk over to them.
# Nothing flies until you type go. While they fly, ENTER cuts both motors.
# Everything printed is also saved in fly_both_log.txt next to this file, and
# each flight's readings are saved in fly_both_flights.csv.
#
#   python fly_both.py          full check (10 restarts), then fly
#   python fly_both.py quick    short check (1 restart), then fly

import csv
import math
import os
import select
import sys
import threading
import time

import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.log import LogConfig
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.crtp import radiodriver
from cflib.utils.power_switch import PowerSwitch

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
MAX_DRIFT = 0.5     # cut the motors if a drone drifts this far, in meters
MAX_HEIGHT = 1.0    # cut the motors if a drone goes this high, in meters
MAX_WANDER = 0.1    # won't fly if position moves this much while sitting still
# ---------------------------------

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fly_both_log.txt')
FLIGHT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fly_both_flights.csv')
MARK = 'system.testLogParam'   # a spare test number; goes back to 0 on restart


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
    info.update(silence=0.0, time=time.time(), got_data=False, rows=None)

    def save(_, data, __):
        now = time.time()
        info['silence'] = max(info['silence'], now - info['time'])
        info.update(x=data['stateEstimate.x'], y=data['stateEstimate.y'],
                    z=data['stateEstimate.z'], battery=data['pm.vbat'],
                    time=now, got_data=True)
        record(info, now, data)

    scf.cf.log.add_config(log)
    log.data_received_cb.add_callback(save)
    log.start()

    # Extra readings, only used to work out what happened afterwards.
    extra = LogConfig(name='extra', period_in_ms=100)
    for which in ('stabilizer.roll', 'stabilizer.pitch', 'stabilizer.yaw'):
        extra.add_variable(which, 'float')
    for which in ('motion.deltaX', 'motion.deltaY'):
        extra.add_variable(which, 'int16_t')
    extra.add_variable('motion.squal', 'uint8_t')
    for which in ('motor.m1', 'motor.m2', 'motor.m3', 'motor.m4'):
        extra.add_variable(which, 'uint16_t')
    try:
        scf.cf.log.add_config(extra)
        extra.data_received_cb.add_callback(
            lambda _, data, __: record(info, time.time(), data))
        extra.start()
    except (KeyError, AttributeError) as why:
        say('  (extra readings are off: %s)' % why)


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


def connect_and_listen(drones, infos):
    """Connect to both and make sure both stay connected."""
    for name in DRONES:
        scf = connect(name)
        drones[name], infos[name] = scf, {}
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
    if not info['got_data'] or time.time() - info['time'] > 0.8:
        return problems + ['not sending any readings']
    # Written as 'not (good)' so a broken reading (NaN) also counts as a problem.
    if not info['battery'] >= MIN_BATTERY:
        problems.append('battery too low (%.2f V)' % info['battery'])
    if not all(abs(info[axis]) <= 0.2 for axis in 'xyz'):
        problems.append('position is off')
    return problems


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


def get_ready(drones, infos, restarts):
    """Restart, connect, listen and check. Tries 3 times by itself."""
    for attempt in range(1, 4):
        try:
            disconnect_all(drones)
            infos.clear()
            if restarts > 1:
                check_flow_decks(restarts)
                restarts = 1
            else:
                restart_all()
            connect_and_listen(drones, infos)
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

def keep_flying(drones, infos, seconds):
    """Wait, while checking for ENTER and for anything going wrong."""
    end = time.time() + seconds
    while time.time() < end:
        for scf in drones.values():
            # If the drone stops hearing this for 1 second, it cuts its motors.
            scf.cf.supervisor.send_emergency_stop_watchdog()
        if select.select([sys.stdin], [], [], 0.1)[0]:
            sys.stdin.readline()
            raise StopNow('You pressed ENTER')
        for name, info in infos.items():
            if not drones[name].is_link_open():
                raise StopNow(name + ' lost connection')
            if time.time() - info['time'] > 0.8:
                raise StopNow(name + ' stopped sending readings')
            dx = info['x'] - info['start_x']
            dy = info['y'] - info['start_y']
            drift = math.hypot(dx, dy)   # straight-line distance from the start
            info['far'] = max(info['far'], drift)
            info['top'] = max(info['top'], info['z'])
            info['low'] = min(info['low'], info['battery'])
            if not (math.isfinite(drift) and math.isfinite(info['z'])):
                raise StopNow(name + ' sent a broken position reading')
            if drift > MAX_DRIFT:
                raise StopNow('%s drifted too far (x %+.2f m, y %+.2f m, height %.2f m)'
                              % (name, dx, dy, info['z']))
            if info['z'] > MAX_HEIGHT:
                raise StopNow(name + ' went too high')


def cut_motors(drones):
    for _ in range(5):
        for scf in drones.values():
            try:
                scf.cf.supervisor.send_emergency_stop()
            except Exception:
                pass
        time.sleep(0.05)


def fly(drones, infos):
    """Hover and land. Returns True only if both landed normally."""
    for info in infos.values():
        info.update(far=0.0, top=0.0, low=info['battery'], began=time.time(), rows=[])
    try:
        say('TAKING OFF! Press ENTER to cut the motors.')
        keep_flying(drones, infos, 0.3)
        for scf in drones.values():
            scf.cf.high_level_commander.takeoff(HEIGHT, 1.5)
        keep_flying(drones, infos, 1.5 + HOVER_TIME)
        say('Landing...')
        for scf in drones.values():
            scf.cf.high_level_commander.land(0.0, 2.0)
        keep_flying(drones, infos, 2.5)
        for scf in drones.values():
            scf.cf.high_level_commander.stop()
        say('DONE! Both landed.')
        return True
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
    # script stops after 0.8 s with no readings, the drone itself after 1 s.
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
