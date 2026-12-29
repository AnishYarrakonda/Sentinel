"""What we measure in one gust.

Deviation = the sideways and forward-back (horizontal) distance between where the
drone is and where it was told to be AT THAT INSTANT. Height is reported beside it.
Measuring to the nearest point of the path instead would hide a gust that pushes
the drone along its path.

  average_cm   average deviation from 0 to 4 s. The main measure (Addendum 1)
  peak_cm      largest deviation. October's main measure, reported beside it
"""

import numpy as np


def errors(part):
    """x, y and z error in meters: where it is minus where it was told to be."""
    return [part[a + '_m'] - part['command_%s_m' % a] for a in 'xyz']


def horizontal(part):
    ex, ey, _ = errors(part)
    return np.hypot(ex, ey)


def distance(part):
    """Straight-line distance from the commanded spot. The safety rules use this."""
    return np.sqrt(sum(e ** 2 for e in errors(part)))


def time_average(t, values):
    """Average over time, so uneven readings don't count extra."""
    return float(np.trapezoid(values, t) / (t[-1] - t[0]))


def path_direction(part):
    """Which way the commanded spot is moving, as unit x and y.

    While it stands still we keep the last direction. For a hover, "along" means
    along the wind.
    """
    x, y, t = part['command_x_m'], part['command_y_m'], part['t']
    dx, dy = np.gradient(x, t), np.gradient(y, t)
    speed = np.hypot(dx, dy)
    good = np.isfinite(speed) & (speed > 0.01)      # 1 cm/s. Slower counts as standing still
    if not good.any():
        return np.ones(len(t)), np.zeros(len(t))
    last = np.maximum.accumulate(np.where(good, np.arange(len(t)), 0))
    last[:np.argmax(good)] = np.argmax(good)
    return dx[last] / speed[last], dy[last] / speed[last]


def recovery_time(t, error, band, hold):
    """Seconds after time zero when it is back in the band and stays there for `hold`.

    We look after the peak, because before the gust arrives the drone is in the band
    anyway. nan: it never left the band. inf: not recovered within the window.
    """
    peak = int(np.argmax(error))
    if error[peak] <= band:
        return float('nan')
    since = None
    for when, inside in zip(t[peak:], error[peak:] <= band):
        if not inside:
            since = None
        elif since is None:
            since = when
        if since is not None and when - since >= hold - 1e-9:
            return float(since)
    return float('inf')


def cut(part, start, end):
    keep = (part['t'] >= start) & (part['t'] <= end)
    return {name: values[keep] for name, values in part.items()}


def measure(follower, settings, stopped_at=None):
    """All measures of one gust, or None if there is nothing to measure.

    stopped_at: when a safety stop landed the drone for drifting too far. From
    then on we count the stop limit as its error. That is only used for the
    "bad gusts kept" version of the results.
    """
    window, limit = settings.get('analysis.window_s'), settings.get('limits.land_if_off_spot_m')
    end = window if stopped_at is None else stopped_at
    part = cut(follower, 0.0, end)
    usable = np.isfinite(horizontal(part))
    part = {name: values[usable] for name, values in part.items()}
    if len(part['t']) < 2:
        return None
    t, error = part['t'], horizontal(part)
    ex, ey, ez = errors(part)
    ux, uy = path_direction(part)
    along, across = ex * ux + ey * uy, ey * ux - ex * uy
    average, peak = time_average(t, error), float(error.max())
    if stopped_at is not None:
        average = (average * stopped_at + limit * (window - stopped_at)) / window
        peak = max(peak, limit)
    lean = np.maximum(np.abs(part['command_roll_deg']), np.abs(part['command_pitch_deg']))
    return {
        'average_cm': 100 * average, 'peak_cm': 100 * peak,
        'average_along_cm': 100 * time_average(t, np.abs(along)),
        'average_across_cm': 100 * time_average(t, np.abs(across)),
        'average_downwind_cm': 100 * time_average(t, np.abs(ex)),
        'average_sideways_cm': 100 * time_average(t, np.abs(ey)),
        'average_height_cm': 100 * time_average(t, np.abs(ez)),
        'peak_along_cm': 100 * float(np.abs(along).max()),
        'peak_across_cm': 100 * float(np.abs(across).max()),
        'error_variance_cm2': 1e4 * float(np.var(error)),
        'recovery_s': recovery_time(t, error, settings.get('analysis.recovery_band_m'),
                                    settings.get('analysis.recovery_hold_s')),
        'peak_command_tilt_deg': float(np.nanmax(lean)) if np.isfinite(lean).any()
        else float('nan')}
