"""Turns one gust's readings into the numbers we compare.

"Error" is the distance between where the drone was and where it was told to be
AT THAT MOMENT, not the distance to the nearest point of the path. Otherwise a
gust that pushes the drone along its own path would look like no error at all.

"Push" is only the part of that error along the wind. On a line across the wind it's how far the
drone is off its line, so trailing behind the moving spot doesn't count as error.
"""

import numpy as np

CM = 100


def average_over_time(t, values, start, end):
    """The average from start to end. Late or uneven readings don't distort it."""
    inside = (t > start) & (t < end)
    times = np.concatenate([[start], t[inside], [end]])
    heights = np.concatenate([[np.interp(start, t, values)], values[inside],
                              [np.interp(end, t, values)]])
    return float(np.trapezoid(heights, times) / (end - start))


def direction_of_travel(t, x, y):
    """Which way the commanded spot is moving, as a unit arrow (x, y).

    When the spot stands still, it keeps the last direction. A drone told to
    hover the whole time gets the wind's direction, +x.
    """
    if len(t) < 2:
        return np.ones_like(t), np.zeros_like(t)
    vx, vy = np.gradient(x, t), np.gradient(y, t)
    speed = np.hypot(vx, vy)
    moving = speed > 0.01      # m/s. Slower than this is standing still
    if not moving.any():
        return np.ones_like(t), np.zeros_like(t)
    last = np.maximum.accumulate(np.where(moving, np.arange(len(t)), -1))
    last[last < 0] = np.argmax(moving)
    return vx[last] / speed[last], vy[last] / speed[last]


def recovery(t, error_m, settings):
    """Seconds from time zero until the drone is back and stays back. None if never.

    The plan says "after the gust". At time zero the gust hasn't arrived, so we
    start looking at the largest error.
    """
    near = settings.get('analysis.recovery_band_m')
    hold = settings.get('analysis.recovery_hold_s')
    since = None
    for time, error in zip(t[np.argmax(error_m):], error_m[np.argmax(error_m):]):
        if error > near:
            since = None
        elif since is None:
            since = time
        if since is not None and time - since >= hold:
            return float(since)
    return None


def measure(drone, settings):
    """Every outcome for one gust. drone holds readings with 't' in seconds."""
    get = settings.get
    start, end = 0.0, get('analysis.window_s')
    good = np.isfinite(sum(drone[c] for c in ('x_m', 'y_m', 'z_m', 'command_x_m',
                                              'command_y_m', 'command_z_m')))
    d = {name: values[good] for name, values in drone.items()}
    t = d['t']
    off = [d[a + '_m'] - d['command_%s_m' % a] for a in 'xyz']
    flat = np.hypot(off[0], off[1])
    full = np.sqrt(flat ** 2 + off[2] ** 2)
    push = abs(off[0])         # x points downwind
    main = {'horizontal': flat, '3d': full, 'push': push}[get('analysis.deviation')]
    ahead_x, ahead_y = direction_of_travel(t, d['command_x_m'], d['command_y_m'])
    along = off[0] * ahead_x + off[1] * ahead_y
    across = -off[0] * ahead_y + off[1] * ahead_x
    window = (t >= start) & (t <= end)
    back = recovery(t[window], flat[window], settings)

    def average(values):
        return CM * average_over_time(t, values, start, end)

    return {
        'average_cm': average(main),                      # the main outcome
        'peak_cm': CM * float(main[window].max()),        # always shown next to it
        'spot_cm': average(flat),                        # the two ways to measure, whichever is main
        'push_cm': average(push),
        'along_cm': average(abs(along)),
        'across_cm': average(abs(across)),
        'height_cm': average(abs(off[2])),
        'average_3d_cm': average(full),
        'variance_cm2': CM ** 2 * float(np.var(off[0][window]) + np.var(off[1][window])),
        'recovery_s': end if back is None else back,      # capped, for plots only
        'recovered': int(back is not None),
        'peak_tilt_deg': float(np.nanmax(np.maximum(abs(d['command_roll_deg'][window]),
                                                    abs(d['command_pitch_deg'][window])))),
        'before_cm': CM * average_over_time(t, main, -get('analysis.before_gust_s'), 0.0),
    }
