"""The discard rules of the approved plan (section 26), applied blind.

judge() never gets the test, the warning type, the delay or the gust type, so it
can't treat one condition differently. blind() is the only door in. A test
swaps all the labels and checks that every answer stays the same.

Every rule that a gust breaks is logged. The names come from shared/gust_log.py.
"""

import numpy as np

from analysis.load_logs import number
from analysis.measures import cut, distance


def blind(row, data):
    """Everything judge() may know about a gust. No condition labels."""
    sent, arrived = (number(row['warning_%s_shared_us' % w]) for w in ('sent', 'arrived'))
    return {
        'has_time_zero': np.isfinite(number(row['flap_switch_shared_us'])),
        'packet_lost': bool(np.isfinite(sent) and not np.isfinite(arrived)),
        'battery_v': [number(row['scout_battery_v']), number(row['follower_battery_v'])],
        'logged_reason': row['discard_reason'] or None,
        'follower': data['follower'], 'scout': data['scout'], 'wind': data['wind']}


def longest_gap(times, start, end):
    """Longest stretch without a reading between start and end, in seconds."""
    inside = times[(times >= start) & (times <= end)]
    return float(np.diff(np.concatenate([[start], inside, [end]])).max())


def tracked_times(part):
    """Times with a real, fresh position. Empty and frozen readings don't count."""
    spot = np.column_stack([part[a + '_m'] for a in 'xyz'])
    fresh = np.isfinite(spot).all(axis=1)
    fresh[1:] &= (np.diff(spot, axis=0) != 0).any(axis=1)
    return part['t'][fresh]


def stop_time(gust, limit):
    """When a drone first got further off its spot than the stop limit. None: never."""
    times = []
    for part in (gust['follower'], gust['scout']):
        if part:
            over = part['t'][(part['t'] >= 0) & (distance(part) > limit)]
            times += [float(over[0])] if len(over) else []
    return min(times, default=None)


def judge(gust, settings):
    """Returns (reasons, stopped_at). An empty list means the gust counts.

    Asks settings for every limit first, so an unknown limit stops the program
    instead of quietly skipping a rule.
    """
    get = settings.get
    before, window = get('analysis.before_gust_s'), get('analysis.window_s')
    gap = get('limits.skip_if_tracking_lost_ms') / 1000
    off_spot, stop = get('limits.skip_if_off_before_gust_m'), get('limits.land_if_off_spot_m')
    tilt, most_wind = get('limits.max_tilt_deg'), get('limits.max_pre_gust_wind_m_s')
    low, high = get('battery.min_usable_v'), get('battery.max_usable_v')

    logged = [gust['logged_reason']] if gust['logged_reason'] else []
    if not gust['has_time_zero']:
        return list(dict.fromkeys(['flap_switch_missing'] + logged)), None
    reasons, follower, scout = [], gust['follower'], gust['scout']
    stopped_at = stop_time(gust, stop)
    if stopped_at is not None and stopped_at <= window:
        reasons.append('stopped_early')
    else:
        stopped_at = None
    end = window if stopped_at is None else stopped_at

    if gust['packet_lost'] or follower is None or longest_gap(follower['t'], -before, end) > gap:
        reasons.append('radio_packet_lost')
    # The scout can be missing only when one drone flies alone, which is Phase 0.
    for part in (follower, scout):
        if part:
            quiet = longest_gap(part['t'], -before, end)        # no message at all
            lost = longest_gap(tracked_times(part), -before, end)
            if lost > gap and (part is scout or lost > quiet):
                reasons.append('tracking_lost')
    if follower:
        early = distance(cut(follower, -before, 0))
        if len(early) and np.nanmax(np.append(early, 0)) > off_spot:
            reasons.append('off_spot_before_gust')
        flown = cut(follower, -before, end)
        leans = [np.abs(flown[n]) for n in ('roll_deg', 'pitch_deg', 'command_roll_deg',
                                            'command_pitch_deg')]
        # 0.01 degrees of slack, because 19.9999 in a log is a drone at a 20 degree limit
        if len(flown['t']) and np.nanmax(np.append(np.concatenate(leans), 0)) >= tilt - 0.01:
            reasons.append('tilt_limit')
    wind = cut(gust['wind'], -before, 0)['wind_m_s'] if gust['wind'] else np.array([])
    wind = wind[np.isfinite(wind)]
    if not len(wind) or wind.mean() > most_wind:     # no reading: we can't show it was calm
        reasons.append('wind_before_gust')
    volts = [v for v, part in zip(gust['battery_v'], (scout, follower)) if part or v == v]
    if not volts or not all(low <= v <= high for v in volts):
        reasons.append('battery_out_of_range')
    return list(dict.fromkeys(reasons + logged)), stopped_at
