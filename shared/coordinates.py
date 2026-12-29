"""Where things are, and how far they are from the flaps.

Zero is on the floor right under the scout spot. x points downwind (away from
the fan wall), z points up, and y points toward the cooler side. All in meters.
The flaps are upwind of zero, so their x is negative.
"""


def x_from_flap_distance(settings, distance_m):
    return distance_m - settings.get('positions.scout_from_flaps_m')


def flap_distance_from_x(settings, x_m):
    return x_m + settings.get('positions.scout_from_flaps_m')


def flaps_x(settings):
    return x_from_flap_distance(settings, 0.0)


def scout_spot(settings):
    return (0.0, settings.get('positions.scout_y_m'), settings.get('positions.scout_height_m'))


def follower_spot(settings):
    """Where the follower's path is centered, for the spacing in [run]."""
    distance = settings.get('positions.follower_from_flaps_%s_m' % settings.get('run.spacing'))
    return (x_from_flap_distance(settings, distance),
            settings.get('positions.follower_y_m'),
            settings.get('positions.follower_height_m'))


def spacing_m(settings):
    """How far the follower is behind the scout, along the wind."""
    return follower_spot(settings)[0] - scout_spot(settings)[0]
