"""Simple versions of the paths, only for the simulator.

The real path code, with its safety checks, belongs in flight/.
"""

import math


def spot_on_path(settings, center, seconds):
    """Where a drone should be, as (x, y, z), this long after starting."""
    get = settings.get
    kind, speed = get('run.path'), get('paths.speed_m_s')
    x, y, z = center
    if kind in ('line', 'across'):  # toward the fans or across the wind, and back
        length = get('paths.%s_length_m' % kind)
        gone = (speed * seconds + length / 2) % (2 * length)
        off = (gone if gone <= length else 2 * length - gone) - length / 2
        return (x, y + off, z) if kind == 'across' else (x + off, y, z)
    if kind == 'circle':
        long = wide = get('paths.circle_width_m') / 2
    elif kind == 'helix':
        long = wide = get('paths.helix_width_m') / 2
    else:
        long, wide = get('paths.ellipse_length_m') / 2, get('paths.ellipse_width_m') / 2
    # Going around at a steady turn rate. On the ellipse that means the speed is
    # only right on average, which is close enough for testing code.
    around = 2 * math.pi * math.sqrt((long ** 2 + wide ** 2) / 2)
    angle = 2 * math.pi * speed * seconds / around
    if kind == 'helix':             # up to the spot's height, then back down
        rise = get('paths.helix_rise_m')
        turns = (angle / (2 * math.pi) / 3) % 2
        z += rise * ((turns if turns <= 1 else 2 - turns) - 1)
    return (x + long * math.cos(angle), y + wide * math.sin(angle), z)
