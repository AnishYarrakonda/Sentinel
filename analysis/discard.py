"""The discard rules from section 26 of the approved plan.

judge() decides if a gust counts. It gets a BlindGust, which has no test name,
controller, warning, delay or gust type in it. So the code can't treat one
condition differently from another, even by mistake.

A gust ends up as one of three things:
    valid       it counts
    discarded   a rule threw it out, and the reason is saved
    undecided   something needed for a rule wasn't logged. It doesn't count until
                a person looks. Nobody guesses.
"""

from collections import namedtuple
from dataclasses import dataclass

import numpy as np

from analysis.logs import number, wrong_condition, wrong_sender

Decision = namedtuple('Decision', 'state reasons details unclear')
LATEST_ARRIVAL_US = 1_000_000   # a message that takes longer than this is lost


@dataclass
class BlindGust:
    """What the rules may see. Times are seconds, and 0 is when the flaps are fully open."""
    has_time_zero: bool
    flaps_told_s: float          # when the flaps were told to open, so below 0
    follower: dict               # its readings
    scout: dict
    wind: dict
    tracking_holes: list         # (start, end) of every reported Lighthouse dropout
    battery_v: tuple             # scout, follower, just before the gust
    lost_messages: int           # messages to the follower that never arrived
    stopped: bool                # the flight program ended this gust early
    wrong_condition: str         # from the label check, '' if the labels are fine
    has_scout: bool = True       # False in Phase 0, where one drone flies alone


def in_seconds(readings, zero_us):
    """A copy of the readings with 't' in seconds from time zero."""
    if readings is None:
        return {'t': np.array([])}
    return {'t': (readings['t_us'] - zero_us) / 1e6} | {
        k: v for k, v in readings.items() if k != 't_us'}


def blind(run, gust, settings, has_scout=True):
    """Copy out only what the rules may see."""
    n = gust['gust_number']
    zero = number(gust['flap_switch_shared_us'])
    end = settings.get('analysis.window_s')
    holes = [((lost - zero) / 1e6, (back - zero) / 1e6)
             for lost, back in tracking_holes(run.events)]
    return BlindGust(
        has_time_zero=bool(np.isfinite(zero)),
        flaps_told_s=(number(gust['flap_command_shared_us']) - zero) / 1e6,
        follower=in_seconds(run.samples.get((n, 'follower')), zero),
        scout=in_seconds(run.samples.get((n, 'scout')), zero),
        wind=in_seconds(run.wind.get(n), zero),
        tracking_holes=holes,
        battery_v=(number(gust['scout_battery_v']), number(gust['follower_battery_v'])),
        lost_messages=lost_messages(run.events, n, zero + end * 1e6, settings),
        stopped=gust['discard_reason'] == 'stopped_early',
        wrong_condition=wrong_condition(gust, settings) or wrong_sender(run, gust), has_scout=has_scout)


def tracking_holes(events):
    """(lost, back) of every Lighthouse dropout in the run, in shared microseconds.

    The flight program only numbers what happens inside a gust's window. A dropout across the edge
    has one numbered end and one without a number, so pair them up before looking at any gust.
    """
    marks = sorted((number(e['sender_time_shared_us']), e['sender'], e['event']) for e in events
                   if e['event'] in ('tracking_lost', 'tracking_back')
                   and np.isfinite(number(e['sender_time_shared_us'])))
    holes, since = [], {}
    for when, drone, event in marks:
        if event == 'tracking_lost':
            since.setdefault(drone, when)
        else:
            holes.append((since.pop(drone, -np.inf), when))
    return holes + [(when, np.inf) for when in since.values()]


def lost_messages(events, gust_number, end_us, settings):
    """How many of this gust's warning messages never arrived.

    Each message is matched with its own arrival. A message sent outside the window has no gust
    number, so it can't count against another gust. Its arrival may come just after the window.
    """
    def when(event):
        return number(event['sender_time_shared_us'])
    sent = sorted(when(e) for e in events if e['event'] == 'warning_sent'
                  and e['gust_number'] == gust_number and when(e) <= end_us)
    arrived = sorted(when(e) for e in events if e['event'] == 'warning_arrived'
                     and e['gust_number'] in (gust_number, '') and np.isfinite(when(e)))
    early = 2000 * settings.get('analysis.max_clock_uncertainty_ms')   # two clocks, both a bit off
    lost = 0
    for start in sent:
        found = next((a for a in arrived if -early <= a - start <= LATEST_ARRIVAL_US), None)
        if found is None:
            lost += 1
        else:
            arrived.remove(found)
    return lost


def longest_hole(times, start, end):
    """The longest time without a reading between start and end, in seconds."""
    before, after = times[times <= start], times[times >= end]
    inside = times[(times > start) & (times < end)]
    edges = [before[-1] if len(before) and start - before[-1] < 1 else start], \
            [after[0] if len(after) and after[0] - end < 1 else end]
    return float(np.max(np.diff(np.concatenate([edges[0], inside, edges[1]]))))


def off_spot_m(drone):
    """Distance from where the drone was told to be at each moment."""
    return np.sqrt(sum((drone[a + '_m'] - drone['command_%s_m' % a]) ** 2 for a in 'xyz'))


def judge(gust, settings):
    get = settings.get
    start, end = -get('analysis.before_gust_s'), get('analysis.window_s')
    # A reading every 10 ms means a 50 ms hole shows up as 50 ms exactly, so allow a hair more.
    longest_gap = get('analysis.max_reading_gap_ms') / 1000 + 1e-3
    longest_dropout = get('limits.skip_if_tracking_lost_ms') / 1000 + 1e-3
    reasons, details, unclear = [], [], []

    def discard(reason, detail):
        reasons.append(reason)
        details.append(detail)

    if gust.wrong_condition:
        discard('shuffle_failed', gust.wrong_condition)
    if gust.stopped:
        discard('stopped_early', 'the flight program ended it')
        # Readings end when the drone lands. That isn't lost radio or tracking too.
        if len(gust.follower['t']):
            end = min(end, max(start, gust.follower['t'][-1]))
    if not gust.has_time_zero:
        discard('flap_switch_missing', 'no time zero')
        return Decision('discarded', reasons, details, unclear)

    # Radio
    if gust.lost_messages:
        discard('radio_packet_lost', '%d warning messages never arrived' % gust.lost_messages)
    hole = longest_hole(gust.follower['t'], start, end)
    readings_ok = hole <= longest_gap
    if not readings_ok:
        discard('radio_packet_lost', 'no follower readings for %.0f ms' % (1000 * hole))

    # Tracking, for both drones
    for name, drone in (('follower', gust.follower), ('scout', gust.scout)):
        if (name == 'follower' and not readings_ok) or (name == 'scout' and not gust.has_scout):
            continue
        seen = drone['t']
        if len(seen):
            seen = seen[np.isfinite(drone['x_m'] + drone['y_m'] + drone['z_m'])]
        hole = longest_hole(seen, start, end)
        if hole > longest_dropout:
            discard('tracking_lost', 'no %s position for %.0f ms' % (name, 1000 * hole))
    for lost, back in gust.tracking_holes:
        inside = min(back, end) - max(lost, start)
        if inside > 0 and back - lost > longest_dropout:
            discard('tracking_lost', 'Lighthouse was gone for %.0f ms' % (1000 * (back - lost)))

    # Where the follower was, and how far it leaned
    if len(gust.follower['t']):
        t = gust.follower['t']
        before = off_spot_m(gust.follower)[(t >= start) & (t < 0)]
        before = before[np.isfinite(before)]
        if not len(before):
            unclear.append("can't see where the follower was before the gust")
        elif before.max() > get('limits.skip_if_off_before_gust_m'):
            discard('off_spot_before_gust', '%.0f cm off before the gust' % (100 * before.max()))
        told = t[np.isfinite(gust.follower['command_x_m'] + gust.follower['command_y_m']
                             + gust.follower['command_z_m'])]
        if readings_ok and not gust.stopped and longest_hole(told, start, end) > longest_gap:
            unclear.append("the log doesn't say where the follower was told to be, for part of "
                           'the gust')
        window = (t >= start) & (t <= end)
        lean = np.maximum(abs(gust.follower['command_roll_deg'][window]),
                          abs(gust.follower['command_pitch_deg'][window]))
        if not np.isfinite(lean).any():
            unclear.append('no commanded tilt, so the tilt rule can not be checked')
        elif np.nanmax(lean) >= get('limits.max_tilt_deg'):
            discard('tilt_limit', 'commanded tilt reached %.0f degrees' % np.nanmax(lean))

    # Wind in the last second before the flaps were told to open (section 25)
    calm = pre_gust_wind(gust.wind, gust.flaps_told_s, get('analysis.before_gust_s'))
    if calm is None:
        unclear.append('no wind readings before the gust, so the wind rule can not be checked')
    elif calm > get('limits.max_pre_gust_wind_m_s'):
        discard('wind_before_gust', '%.2f m/s before the gust' % calm)

    # Battery, both drones
    low, high = get('battery.min_usable_v'), get('battery.max_usable_v')
    for name, volts in zip(('scout', 'follower'), gust.battery_v):
        if name == 'scout' and not gust.has_scout:
            continue
        if not np.isfinite(volts):
            unclear.append('no %s battery voltage' % name)
        elif not low <= volts <= high:
            discard('battery_out_of_range', '%s battery at %.2f V' % (name, volts))

    state = 'discarded' if reasons else 'undecided' if unclear else 'valid'
    return Decision(state, reasons, details, unclear)


def pre_gust_wind(wind, flaps_told_s, seconds):
    """Average wind just before the flaps were told to open. None if half of that time or more
    has no readings."""
    t = wind['t']
    if not len(t) or not np.isfinite(flaps_told_s):
        return None
    good = np.isfinite(wind['wind_m_s']) & (t >= flaps_told_s - seconds) & (t < flaps_told_s)
    # One lucky reading doesn't say what the wind did for a whole second.
    if not good.any() or longest_hole(t[good], flaps_told_s - seconds, flaps_told_s) > seconds / 2:
        return None
    return float(wind['wind_m_s'][good].mean())
