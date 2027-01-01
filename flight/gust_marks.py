"""Marks a gust that breaks a rule for throwing it out (approved plan, section 26).

This looks only at the drones. The missing flap switch and the wind before a gust are
checked in rig/ and analysis/. It never looks at which test the gust belongs to.
"""

import math

US = 1_000_000


def in_window(settings, row, switch_us):
    """From 1 s before the flap switch to 4 s after it."""
    when = row['sender_time_shared_us']
    return when is not None and (switch_us - settings.get('analysis.before_gust_s') * US <= when
                                 <= switch_us + settings.get('analysis.window_s') * US)


def broken_rules(settings, samples, events, switch_us, stopped, warning_lost,
                 measured='follower', batteries=()):
    """(reasons, rules that couldn't be checked). samples and events are log rows.

    batteries: the voltages written in gusts.csv, from before the random wait. analysis/ judges
    those, so a gust they rule out has to be flown again now, not weeks later.
    measured: the drone these rules are about. It's the scout only when the scout flies alone.
    """
    get, reasons, unchecked = settings.get, [], []
    drones = {}
    for row in samples:
        if in_window(settings, row, switch_us):
            drones.setdefault(row['drone'], []).append(row)
    follower = drones.get(measured, [])

    if stopped:
        reasons.append('stopped_early')

    start = switch_us - get('analysis.before_gust_s') * US
    end = switch_us + get('analysis.window_s') * US

    def longest_gap(rows):
        times = [start] + sorted(row['sender_time_shared_us'] for row in rows) + [end]
        return max(b - a for a, b in zip(times, times[1:]))
    longest = longest_gap(follower)
    if warning_lost or longest > get('flight.max_reading_gap_ms') * 1000:
        reasons.append('radio_packet_lost')

    before = [row for row in follower if row['sender_time_shared_us'] < switch_us]
    if any(not _off(row) <= get('limits.skip_if_off_before_gust_m') for row in before):
        reasons.append('off_spot_before_gust')

    # The drone stops asking for more tilt exactly at its limit.
    tilts = [abs(row[name]) for row in follower for name in ('command_roll_deg',
                                                             'command_pitch_deg')]
    if any(not tilt < get('limits.max_tilt_deg') - 0.05 for tilt in tilts):
        reasons.append('tilt_limit')

    # Without readings nobody knows if the other drone was tracked. analysis/ says the same.
    others = [rows for name, rows in drones.items() if name != measured]
    if _tracking_gap(events, start, end) or any(
            longest_gap(rows) > get('limits.skip_if_tracking_lost_ms') * 1000 for rows in others):
        reasons.append('tracking_lost')

    if settings.is_unknown('battery.min_usable_v') or settings.is_unknown('battery.max_usable_v'):
        unchecked.append('battery_out_of_range')
    else:
        volts = [min(rows, key=lambda row: row['sender_time_shared_us'])['battery_v']
                 for rows in drones.values()]
        if not all(get('battery.min_usable_v') <= v <= get('battery.max_usable_v')
                   for v in volts + list(batteries)):
            reasons.append('battery_out_of_range')
    return reasons, unchecked


def _off(row):
    try:
        return math.dist([row[a + '_m'] for a in 'xyz'],
                         [row['command_%s_m' % a] for a in 'xyz'])
    except TypeError:            # no commanded spot, because it was coming down
        return math.nan


def _tracking_gap(events, start, end):
    """Was either drone's Lighthouse gone for part of the window?"""
    gone = {}                    # drone -> when its gap began
    for row in sorted((r for r in events if r['event'] in ('tracking_lost', 'tracking_back')
                       and r['sender_time_shared_us'] is not None),
                      key=lambda r: r['sender_time_shared_us']):
        if row['event'] == 'tracking_lost':
            gone[row['sender']] = row['sender_time_shared_us']
        elif gone.pop(row['sender'], end) < end and row['sender_time_shared_us'] > start:
            return True
    return any(began < end for began in gone.values())
