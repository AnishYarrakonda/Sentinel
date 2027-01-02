"""Turns what a person picked on the screen into a flight.

It only picks numbers. The plans, the checks and the flying are the ones in flight/, the same
as when someone types the command in Terminal.

A setup looks like {'drone': 'Drone 1', 'flight': 'circle', 'circle.size': 0.25, ...}.
"""

import argparse
from dataclasses import dataclass

from flight import fly_path, two_marks
from flight.flight import Flight
from flight.paths import make_plans
from flight.room_check import room_problems
from shared.coordinates import flaps_x, follower_spot
from shared.settings import SettingWrong, load

DRONES = ('Drone 1', 'Drone 2')
MARK_FLIGHTS = {'hover': 'Hover', 'trip': 'X 1 to X 2'}
FREE = {'free': 'Free flight'}         # go, drag it up, move it, drag it down
PATHS = {'line': 'Line', 'circle': 'Circle', 'ellipse': 'Ellipse', 'helix': 'Helix'}
SIZE = {'line': ('Length', 'paths.line_length_m'), 'circle': ('Width', 'paths.circle_width_m'),
        'ellipse': ('Length', 'paths.ellipse_length_m'), 'helix': ('Width', 'paths.helix_width_m')}
SLIDERS = {     # the name on screen, the unit, one step, and the limits in [drone_app]
    'size': ('Size', 'm', 0.05, 'size_m'), 'speed': ('Speed', 'm/s', 0.05, 'speed_m_s'),
    'height': ('Height', 'm', 0.05, 'height_m'), 'laps': ('Laps', '', 1, 'laps'),
    'up': ('Time over X 1', 's', 1, 'hover_s')}
PICTURE_POINTS = 240


@dataclass
class Ready:
    """Everything fly() in flight/fly_path.py needs."""
    settings: object
    plans: dict
    kind: type                     # Flight, or MarksFlight for the X's
    label: str                     # how the log's name starts
    free: bool = False             # a person takes it up, moves it and brings it down

    @property
    def plan(self):
        return self.plans['follower']


def sliders_for(flight):
    return ['size', 'speed', 'height', 'laps'] if flight in PATHS else \
        ['up'] if flight == 'hover' else []


def limits(settings, slider):
    return settings.get('drone_app.' + SLIDERS[slider][3])


def quicker(settings):
    """The settings for a pretend drone: the same flight and checks, but faster. Never for a real one."""
    get = lambda name: settings.get('drone_app.pretend.' + name)
    return settings.changed(
        {'drone_app.' + name: get(name) for name in (
            'steer_speed_m_s', 'steer_limit_m', 'free_height_m', 'free_around_m', 'speed_m_s')}
        | {'flight.' + name: get(name) for name in ('climb_speed_m_s', 'land_speed_m_s')}
        | {'paths.speed_up_m_s2': get('speed_up_m_s2'), 'paths.speed_m_s': get('usual_speed_m_s')})


def chosen(settings, quick):
    return quicker(settings) if quick else settings


def check_setup(setup, real=False, quick=False):
    """Stop on anything the screen shouldn't send. Returns {slider: number}."""
    flight = setup.get('flight')
    if setup.get('drone') not in DRONES:
        raise SettingWrong('Pick Drone 1 or Drone 2. Two at once is not available yet')
    if flight not in MARK_FLIGHTS | FREE | PATHS:
        raise SettingWrong('There is no flight called %r' % flight)
    if real:                       # no numbers to pick
        if flight in PATHS:
            raise SettingWrong('A real drone only flies the hover, X 1 to X 2 and Free flight here')
        return {}
    settings, values = chosen(load(), quick), {}
    for slider in sliders_for(flight):
        value = setup.get('%s.%s' % (flight, slider))
        low, high = limits(settings, slider)
        if type(value) not in (int, float) or not low - 1e-9 <= value <= high + 1e-9:
            raise SettingWrong('%s has to be from %g to %g'
                               % (SLIDERS[slider][0], low, high))
        values[slider] = round(value) if slider == 'laps' else value
    return values


def build(setup, real=False, quick=False):
    """The same settings and plans the Terminal commands use, with this person's numbers.
    quick: a pretend drone that may fly faster than the real one."""
    if real and quick:
        raise SettingWrong('The quick numbers are only for a pretend drone')
    values, flight, drone = check_setup(setup, real, quick), setup['flight'], setup['drone']
    if flight in MARK_FLIGHTS | FREE:
        settings = chosen(two_marks.choose_settings(not real, drone), quick)
        label = ('Practice-' if real else 'SIM-') + flight
        if flight in FREE:
            return build_free(settings, drone, label)
        plan = two_marks.make_plan(settings, flight)
        if flight == 'hover' and not real:
            x1, _ = two_marks.MARKS[drone]
            plan = two_marks.MarksPlan(settings, x1, x1, values['up'])
        return Ready(settings, {'follower': plan}, two_marks.MarksFlight, label)
    words = argparse.Namespace(pretend=True, phase0=None, path=flight, spacing=None,
                               scout_battery=None, follower_battery=None)
    changes = {SIZE[flight][1]: values['size'], 'paths.speed_m_s': values['speed'],
               'positions.follower_height_m': values['height'], 'run.follower_drone': drone,
               'run.scout_drone': DRONES[1 - DRONES.index(drone)]}
    if flight == 'ellipse':
        changes['paths.ellipse_width_m'] = values['size'] / 2       # the shape stays the same
    settings = chosen(fly_path.choose_settings(words), quick).changed(changes)
    plans = make_plans(settings, {'follower': follower_spot(settings)}, values['laps'])
    return Ready(settings, plans, Flight, fly_path.label_for(words))


def build_free(settings, drone, label):
    """The hover over X 1, but longer, and a person moves it. Same checks and limits."""
    longest = settings.get('drone_app.free_s')
    settings = settings.changed({'flight.max_flight_s': longest + 10})      # and the landing
    x1, _ = two_marks.MARKS[drone]
    climb_s = two_marks.MarksPlan(settings, x1, x1, 0.0).climb.seconds
    plan = two_marks.MarksPlan(settings, x1, x1, longest - climb_s)
    return Ready(settings, {'follower': plan}, two_marks.MarksFlight, label, True)


def free_box(ready):
    """Where the target can go in Free flight: ((lowest, highest) for x, y and z), in X 1's
    own numbers."""
    get = ready.settings.get
    (x1, y1), (x2, _) = two_marks.MARKS[get('run.follower_drone')]
    around = get('drone_app.free_around_m')
    return ((x1 - around, x2 + around), (y1 - around, y1 + around),
            tuple(get('drone_app.free_height_m')))


def problems(ready, room=True):
    """Why this flight doesn't fit, in plain words. An empty list means it fits."""
    get, plan, found = ready.settings.get, ready.plan, []
    if room and ready.kind is Flight:
        found += room_problems(ready.settings, ready.plans)
    coming_down = plan.above[2] / get('flight.land_speed_m_s') + 1
    longest = get('flight.max_flight_s')
    if plan.end_s + coming_down > longest:
        found.append('it takes %.0f s, and the longest flight allowed is %.0f s'
                     % (plan.end_s + coming_down, longest))
    return found


def allowed(setup, slider, quick=False):
    """How far this slider can go before something doesn't fit, if the others stay put."""
    name, step = '%s.%s' % (setup['flight'], slider), SLIDERS[slider][2]
    low, high = limits(chosen(load(), quick), slider)
    room = slider in ('size', 'height')      # the other two don't change where it goes

    def fits(steps):
        return not problems(build(setup | {name: low + steps * step}, quick=quick), room)

    here, last = round((setup[name] - low) / step), round((high - low) / step)

    def farthest(good, end):
        """Between a value that fits and the end of the slider. Halves the gap each time."""
        if fits(end):
            return end
        while abs(end - good) > 1:
            middle = (good + end) // 2
            good, end = (middle, end) if fits(middle) else (good, middle)
        return good
    return [round(low + steps * step, 4) for steps in (farthest(here, 0), farthest(here, last))]


def picture(ready):
    """What the screen draws before takeoff."""
    plan = ready.plan
    end = plan.end_s if ready.kind is not Flight else plan.path_start_s + plan.path.time_for(1)
    if ready.kind is Flight and ready.settings.get('run.path') != 'line':
        end = plan.path_start_s + plan.path.lap_seconds + 1.5        # a whole lap at full speed
    spots = [plan.spot(end * n / PICTURE_POINTS) for n in range(PICTURE_POINTS + 1)]
    marks = []
    if ready.kind is not Flight:
        drone = ready.settings.get('run.follower_drone')
        marks = [{'name': 'X %d' % n, 'x': x, 'y': y}
                 for n, (x, y) in enumerate(two_marks.MARKS[drone], 1)]
    shown = {'path': [[round(v, 4) for v in spot] for spot in spots], 'marks': marks,
             'start': list(plan.floor_spot[:2]), 'seconds': round(plan.end_s, 1)}
    if ready.free:
        shown['box'] = free_box(ready)
        shown['land_below'] = ready.settings.get('drone_app.drag_down_m')
    if ready.kind is Flight:
        shown['flaps_x'] = flaps_x(ready.settings)
    return shown


def preview(setup, ranges=True, real=False, quick=False):
    """The answer each time a number changes on the screen. Without ranges it's quick enough to
    redraw the path while a slider moves."""
    try:
        ready = build(setup, real, quick)
    except SettingWrong as why:
        return {'ok': False, 'why': [str(why)]}
    why = problems(ready)
    answer = {'ok': not why, 'why': why} | picture(ready)
    if ranges and not real:
        full = {s: limits(ready.settings, s) for s in sliders_for(setup['flight'])}
        answer['ranges'] = full if why else {s: allowed(setup, s, quick) for s in full}
    return answer


def options(settings, real=False, quick=False):
    """What a person can pick. The starting values are the ones the Terminal commands use,
    except a quick pretend drone's speed."""
    settings = chosen(settings, quick)
    usual = {'speed': settings.get('paths.speed_m_s'), 'laps': settings.get('flight.laps'),
             'height': settings.get('positions.follower_height_m'), 'up': two_marks.HOVER_S}
    flights, first = [], {'drone': DRONES[0], 'flight': 'hover'}
    for flight, name in (MARK_FLIGHTS | FREE | ({} if real else PATHS)).items():
        sliders = []
        for slider in () if real else sliders_for(flight):
            title, unit, step, _ = SLIDERS[slider]
            value = usual.get(slider)
            if slider == 'size':
                title, value = SIZE[flight][0], settings.get(SIZE[flight][1])
            low, high = limits(settings, slider)
            sliders.append({'id': slider, 'name': title, 'unit': unit, 'min': low, 'max': high,
                            'step': step, 'value': value, 'digits': 0 if step == 1 else 2})
            first['%s.%s' % (flight, slider)] = value
        note = ''
        if flight in MARK_FLIGHTS:
            note = 'Always %g m high and %g m/s, the numbers we practice with.' % (
                two_marks.HEIGHT_M, two_marks.SPEED_M_S)
        elif flight in FREE:
            note = 'Type go, drag the drone up, move it, drag it down. From %g to %g m high.' % tuple(
                settings.get('drone_app.free_height_m'))
        flights.append({'id': flight, 'name': name, 'sliders': sliders, 'note': note})
    drones = [{'name': name, 'ok': True} for name in DRONES] + [{'name': 'Both', 'ok': False}]
    return {'first': first, 'drones': drones, 'flights': flights, 'room': room_to_draw(settings)}


def room_to_draw(settings):
    """The room for the 3D picture, in X 1's own numbers. Only for drawing: no check uses it."""
    get = settings.get
    flaps = get('drone_app.x1_from_flaps_m')             # from X 1 back to the flaps
    far = 'room.far_wall_from_flaps_m'                   # nobody measured it, so this can be the guess
    if settings.is_unknown(far):
        settings = settings.changed({far: settings.group('sim.stands_in_for')[far]})
    side = get('room.cooler_side_wall_y_m')
    return {
        'flaps': flaps, 'ceiling': get('room.ceiling_m'),
        'blank_x': get('room.blank_wall_from_flaps_m') - flaps,
        'corner_x': get('room.cooler_corner_from_flaps_m') - flaps,
        'far_x': settings.get(far) - flaps, 'desk_y': get('room.desk_side_wall_y_m'), 'side_y': side,
        'wide_y': side + get('sim.room_shape.wider_past_cooler_m'),
        'marks': [[0.0, 0.0], [1.0, 0.0]],
        'stations': [{'id': n, 'aim': get('drone_app.station_%d_aim' % n), 'at': [
            get('base_stations.station_%d_from_flaps_m' % n) - flaps,
            get('base_stations.station_%d_y_m' % n),
            get('base_stations.station_%d_height_m' % n)]} for n in (1, 2)],
        'furniture': {name: [get('sim.furniture.%s.%s' % (name, size))
                             for size in ('from_flaps_m', 'y_m', 'height_m')]
                      for name in settings.names('sim.furniture')}}
