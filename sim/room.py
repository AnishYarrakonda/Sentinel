"""The pretend room: walls, furniture and the fan wall, all as simple boxes.

It answers two questions about a path:
    How much room is left before a drone touches something?
    Can each base station see the drone the whole way?

The furniture and the room's length are GUESSES (see [sim.furniture] in settings.toml),
so the answers are for practice and finding problems. They are not measurements.
"""

import math
from collections import namedtuple

from shared.coordinates import x_from_flap_distance

WALL_M = 0.05        # how thick to draw a wall. Only its inside face matters
LOOK_S = 0.05        # how often to look along a path
STATIONS = (1, 2)

Box = namedtuple('Box', 'name kind low high')       # low and high are opposite corners (x, y, z)


def room_boxes(settings, as_it_is=False):
    """Everything a drone could hit or that could block a base station.

    as_it_is=True also puts back what should be moved out before a flight."""
    get = settings.get

    def box(name, kind, from_flaps, y, height):
        x = [x_from_flap_distance(settings, d) for d in from_flaps]
        return Box(name, kind, (x[0], y[0], 0.0), (x[1], y[1], height))

    ceiling = get('room.ceiling_m')
    near, corner, far = (get('room.blank_wall_from_flaps_m'),
                         get('room.cooler_corner_from_flaps_m'), get('room.far_wall_from_flaps_m'))
    desk_y, cooler_y = get('room.desk_side_wall_y_m'), get('room.cooler_side_wall_y_m')
    wide_y = cooler_y + get('sim.room_shape.wider_past_cooler_m')
    boxes = [
        box('wall behind the fans', 'wall', (near - WALL_M, near), (desk_y, cooler_y), ceiling),
        box('desk side wall', 'wall', (near, far), (desk_y - WALL_M, desk_y), ceiling),
        box('cooler side wall', 'wall', (near, corner), (cooler_y, cooler_y + WALL_M), ceiling),
        box('wall past the cooler corner', 'wall', (corner - WALL_M, corner),
            (cooler_y + WALL_M, wide_y), ceiling),
        box('cooler side wall past the corner', 'wall', (corner, far),
            (wide_y, wide_y + WALL_M), ceiling),
        box('far wall', 'wall', (far, far + WALL_M), (desk_y, wide_y), ceiling)]
    # The fans, flaps and side plates together count as one solid block down to the floor.
    half = get('fans.grid_width_m') / 2
    top = max(get('fan_wall.side_plate_height_m'),
              get('fans.center_height_m') + get('fans.grid_height_m') / 2)
    boxes.append(box('fan wall', 'fan wall', (-get('fan_wall.side_plate_depth_m'), 0.0),
                     (-half, half), top))
    for group in ['sim.furniture'] + ['sim.furniture_to_move'] * as_it_is:
        for name in settings.names(group):
            boxes.append(box(name, 'furniture',
                             *(get('%s.%s.%s' % (group, name, size))
                               for size in ('from_flaps_m', 'y_m', 'height_m'))))
    for one in boxes:
        if not all(a < b for a, b in zip(one.low, one.high)):
            raise ValueError('the sizes of the %s are the wrong way around' % one.name)
    return boxes


def station_spot(settings, number):
    get = settings.get
    return (x_from_flap_distance(settings, get('base_stations.station_%d_from_flaps_m' % number)),
            get('base_stations.station_%d_y_m' % number),
            get('base_stations.station_%d_height_m' % number))


def gap_to(box, spot):
    """Distance from a spot to the nearest point of a box, in meters. 0 means inside."""
    return math.hypot(*(max(low - p, 0.0, p - high)
                        for low, p, high in zip(box.low, spot, box.high)))


def crosses(box, a, b):
    """Does the straight line from a to b go through the box?"""
    enter, leave = 0.0, 1.0        # the part of the line that is inside, as shares of it
    for low, high, start, end in zip(box.low, box.high, a, b):
        move = end - start
        if abs(move) < 1e-12:
            if not low < start < high:
                return False
            continue
        first, last = sorted(((low - start) / move, (high - start) / move))
        enter, leave = max(enter, first), min(leave, last)
    return enter < leave


def in_the_way(boxes, station, spot):
    """The name of the first thing between a base station and a spot, or None."""
    return next((box.name for box in boxes if crosses(box, station, spot)), None)


def around(spot, limit):
    """The spot, and the spots a drone may drift to before it has to land."""
    spots = [spot]
    for axis in range(3):
        for shift in (-limit, limit):
            moved = list(spot)
            moved[axis] = max(0.0, moved[axis] + shift) if axis == 2 else moved[axis] + shift
            spots.append(tuple(moved))
    return spots


def parts_of(plan):
    """The spots of one flight: {'takeoff': [...], 'path': [...]}. Landing is takeoff in reverse."""
    end = plan.path_start_s + plan.path.time_for(1)
    parts = {'takeoff': [], 'path': []}
    for n in range(int(end / LOOK_S) + 2):
        t = n * LOOK_S
        parts['takeoff' if t < plan.path_start_s else 'path'].append(plan.spot(min(t, end)))
    return parts


def half_size(settings):
    """From the middle of a drone to its corners. It can point any way."""
    return math.hypot(settings.get('drone_body.width_m'),
                      settings.get('drone_body.length_m')) / 2


def look_at(settings, plan, as_it_is=False):
    """What one drone's flight looks like in this room.

    Returns the thing it comes nearest to, how much room is left if it is already at its
    0.30 m limit, and for each base station what blocks the view, how often, in each part.
    """
    boxes = room_boxes(settings, as_it_is)
    limit = settings.get('limits.land_if_off_spot_m')
    parts = parts_of(plan)
    left, thing = min((gap_to(box, spot) - limit - half_size(settings), box.name)
                      for spots in parts.values() for spot in spots for box in boxes)
    views = {}
    for number in STATIONS:
        station = station_spot(settings, number)
        for part, spots in parts.items():
            on_spot = [in_the_way(boxes, station, spot) for spot in spots]
            drifted = [next((name for s in around(spot, limit)[1:]
                             if (name := in_the_way(boxes, station, s))), None) for spot in spots]
            views[number, part] = {
                'blocked': sum(map(bool, on_spot)) / len(spots),
                'blocked_if_drifted': sum(1 for a, b in zip(on_spot, drifted) if a or b)
                / len(spots),
                'by': sorted({name for name in on_spot + drifted if name})}
    return {'room_left_m': left, 'nearest': thing, 'views': views}


def move_needed(settings, plans, number, axis, as_it_is=False):
    """How far this base station has to move before it sees both drones everywhere, even at
    their 0.30 m limit. axis is 'up', or 'middle' for toward the middle of the fan wall.
    In 5 cm steps. None if no spot that way works."""
    boxes = room_boxes(settings, as_it_is)
    limit = settings.get('limits.land_if_off_spot_m')
    spots = [s for plan in plans.values() for part in parts_of(plan).values()
             for spot in part[::4] + part[-1:] for s in around(spot, limit)]
    x, y, z = station_spot(settings, number)
    room = settings.get('room.ceiling_m') - z if axis == 'up' else abs(y)
    for step in range(int(room / 0.05) + 1):
        move = 0.05 * step
        spot = (x, y, z + move) if axis == 'up' else (x, y - math.copysign(move, y), z)
        if not any(in_the_way(boxes, spot, s) for s in spots):
            return move
    return None
