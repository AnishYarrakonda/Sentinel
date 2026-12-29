"""Checks that a flight fits before anyone can type go.

A drone may be up to 0.30 m off its spot before it has to land. So the question
isn't "does the path fit?" but "does it still fit if the drone is at that limit?"
"""

import itertools
import math

from shared.coordinates import flap_distance_from_x, x_from_flap_distance

STEP_S = 0.02


def room_problems(settings, plans):
    """Everything that doesn't fit, in plain words. An empty list means it fits."""
    get = settings.get
    limit = get('limits.land_if_off_spot_m')
    # A drone can point any way, so count its corners.
    half_size = math.hypot(get('drone_body.width_m'), get('drone_body.length_m')) / 2
    around = limit + half_size
    up_down = limit + get('drone_body.height_m') / 2
    gap = get('flight_area.min_gap_to_things_m')
    problems = []

    def need(have_m, need_m, what):
        if not have_m >= need_m - 1e-9:     # 'not (good)' also catches a broken number
            problems.append('%s: %.2f m left over, but it needs %.2f m' % (what, have_m, need_m))

    timelines = {}
    for role, plan in plans.items():
        # The climb, the way over and one lap cover every place it will go.
        end = plan.path_start_s + plan.path.lap_seconds + plan.path.time_for(1)
        times = [n * STEP_S for n in range(int(end / STEP_S) + 2)]
        spots = [plan.spot(t) for t in times]
        timelines[role] = spots
        low = [min(axis) for axis in zip(*spots)]
        high = [max(axis) for axis in zip(*spots)]
        up = [s for t, s in zip(times, spots) if t >= plan.path_start_s]

        need(flap_distance_from_x(settings, low[0]) - around,
             get('flight_area.min_gap_to_flaps_m'), '%s, to the flaps' % role)
        need(get('flight_area.from_flaps_end_m') - flap_distance_from_x(settings, high[0]) - around,
             gap, '%s, to the downwind end of the clear area' % role)
        need(low[1] - around - max(get('flight_area.desk_side_y_m'),
                                   get('room.desk_side_wall_y_m')), gap, '%s, desk side' % role)
        need(min(get('flight_area.cooler_side_y_m'), get('room.cooler_side_wall_y_m'))
             - high[1] - around, gap, '%s, cooler side' % role)
        need(get('room.ceiling_m') - high[2] - up_down, gap, '%s, to the ceiling' % role)
        need(min(s[2] for s in up) - up_down, get('flight_area.min_height_m'),
             '%s, above the floor' % role)

        # Tracking
        for number in (1, 2):
            station = [x_from_flap_distance(settings,
                                            get('base_stations.station_%d_from_flaps_m' % number)),
                       get('base_stations.station_%d_y_m' % number),
                       get('base_stations.station_%d_height_m' % number)]
            corners = itertools.product((low[0] - around, high[0] + around),
                                        (low[1] - around, high[1] + around),
                                        (0.0, high[2] + up_down))
            need(get('base_stations.range_m') - max(math.dist(station, c) for c in corners), 0.0,
                 '%s, range of base station %d' % (role, number))
            need(station[2] - get('base_stations.best_below_station_m') - high[2] - up_down, 0.0,
                 '%s, below base station %d' % (role, number))

    if len(plans) == 2:
        closest = min(math.dist(a, b) for a, b in zip(*timelines.values()))
        need(closest - 2 * around, get('flight_area.min_gap_between_drones_m'),
             'between the drones')
    return problems
