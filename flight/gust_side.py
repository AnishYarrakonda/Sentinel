"""The drones' side of a gust test. rig/ runs the fans and flaps and calls this.

    side.get_ready(gust)      before the random wait. Call again until it's True
    side.next_spot()          when the follower passes the spot where every gust starts
    side.still_ready()        False as soon as anything lands: close the flaps, stop the fans
    side.send_reference(data) reference tests only
    side.gust_over(n, switch) after the 4 s window: cuts out the samples, applies the rules
    side.log_fields()         the drone columns for gusts.csv

The follower's controller must never learn about a gust any other way than by a
warning. So on_warning is the only thing here that tells it anything, and rig/ gives
the flap time only after the window is over.
"""

import dataclasses
import json
from collections import deque

from flight.gust_marks import broken_rules, in_window
from flight.safety import distance
from shared.coordinates import follower_spot
from shared.settings import SettingWrong, check_run
from shared.warning import DelayQueue, hold_before_sending_ms, pack, unpack
from warning.arrival import estimate
from warning.routes import Routes

SET_UP_AGAIN_US = 500_000

# Before a real gust test, every rule for throwing out a gust needs its number.
NEEDED_TO_JUDGE = ['battery.min_usable_v', 'battery.max_usable_v', 'limits.max_tilt_deg']


def check_gust_run(settings, phase_0=False):
    """Stop before takeoff if a gust test isn't ready to be flown."""
    check_run(settings)
    if not settings.get('flight.phase_0_page_approved'):
        raise SettingWrong('The Phase 0 page is not approved yet, so no gust test can fly.')
    for name in [] if phase_0 else NEEDED_TO_JUDGE:      # Phase 0 is what measures them
        settings.get(name)
    if settings.get('run.warning_route') == 'drone_to_drone':
        settings.get('warning.radio_hop_ms')


class GustSide:
    def __init__(self, flight, on_warning=None, phase_0=False):
        """on_warning(warning, arrival) gets each warning once the added delay is over."""
        check_gust_run(flight.settings, phase_0)
        self.flight, self.settings, self.on_warning = flight, flight.settings, on_warning
        # The follower is the one we measure. In one Phase 0 recording the scout flies alone.
        self.measured = 'follower' if 'follower' in flight.drones else 'scout'
        self.routes = Routes(self.settings.get('run.warning_route'),
                             {role: self._sender(role) for role in flight.drones}, self._routed)
        flight.on_packet, flight.on_step = self.routes.receive, self._move_warnings
        self.gust = None
        self.queue = DelayQueue(0)
        self.first = {}
        self.sent = self.arrived = 0     # this gust's warning messages
        self.fields = {}
        self.wanted = deque()        # what rig/ asked to send, for the flight's thread to do
        self._set_up_us = None       # when the apps were last told what to do
        self.batteries = {}

    def _sender(self, role):
        drone = self.flight.drones[role]
        return lambda data: self.flight.send(drone, drone.link.send_packet, data)

    # ---------- called by rig/ ----------

    def get_ready(self, gust):
        """gust: gust_number, test, warning ('none', 'scout' or 'reference'), added_delay_ms."""
        flight, now = self.flight, self.flight.now_us()
        warned = gust['warning'] != 'none'
        if self.gust is None or gust['gust_number'] != self.gust['gust_number']:
            if warned and len(flight.drones) < 2 and not self._can_warn_alone(gust):
                raise ValueError('a test with a warning needs both drones')
            self.first, self.fields, self.batteries = {}, {}, {}
            self.sent = self.arrived = 0
            self.queue = DelayQueue(gust['added_delay_ms'])
            self.wanted.clear()
            self._set_up_us, self.routes.ready = None, dict.fromkeys(flight.drones, False)
            self.gust = gust
        apps_ready = self.routes.is_ready() or not warned
        if (len(flight.drones) == 2 or warned) and (
                self._set_up_us is None or not apps_ready
                and now - self._set_up_us > SET_UP_AGAIN_US):
            self._set_up_us = now
            by_scout = gust['warning'] == 'scout'
            self.wanted.append(('set_up', by_scout, hold_before_sending_ms(
                self.settings, 'scout') if by_scout else 0))
        if not apps_ready:
            return False
        if not flight.all_on_path():
            return False
        limit = self.settings.get('limits.skip_if_off_before_gust_m')
        if not all(distance(d.place(), d.goal) <= limit and not d.tracking.lost
                   for d in flight.drones.values()):
            return False
        self.batteries = {role: d.reading['battery_v'] for role, d in flight.drones.items()}
        return True

    def _can_warn_alone(self, gust):
        """The reference warning goes from the computer straight to the follower, without a scout."""
        return (self.measured == 'follower' and gust['warning'] == 'reference'
                and self.routes.route == 'computer')

    def next_spot(self):
        """(seconds until the follower passes the chosen spot, seconds for one lap). None if it
        hovers. Asked at the same moment before every gust, so it gives nothing away."""
        plan = self.flight.drones[self.measured].plan
        if not plan.moves:
            return None
        lap = plan.path.lap_seconds
        share = self.settings.get('gust_schedule.flaps_open_at_lap_share')
        return (plan.seconds_to_lap_start(self.flight.seconds()) + share * lap) % lap, lap

    def still_ready(self):
        return self.flight.all_on_path()

    def send_reference(self, data):
        if not self.gust or self.gust['warning'] != 'reference':
            raise ValueError('only a reference test may send the reference warning')
        self.wanted.append(('reference', data))

    def scout_warns(self, data):
        """For a wind estimate that runs on the computer. The scout then sends it.

        Its times are shared time, like in every message.
        """
        if self.gust and self.gust['warning'] == 'scout':
            self.wanted.append(('scout', data))

    def gust_over(self, gust_number, switch_shared_us):
        """Call after the 4 s window. switch_shared_us is None if the switch never closed."""
        rows = self.flight.take_rows()
        fields = {
            'scout_battery_v': self.batteries.get('scout'),
            'follower_battery_v': self.batteries.get('follower'),
            'warning_sent_shared_us': self.first.get('sent'),
            'warning_arrived_shared_us': self.first.get('arrived'),
            'warning_released_shared_us': self.first.get('released'),
            'predicted_arrival_shared_us': self.first.get('predicted'),
            'discard_reason': None}
        stopped = not self.flight.all_on_path()
        reasons, unchecked = (['stopped_early'] if stopped else []), []
        if switch_shared_us is not None:
            for name in ('samples', 'events'):
                for row in rows[name]:
                    if in_window(self.settings, row, switch_shared_us):
                        row['gust_number'] = gust_number
            tried = 'sent' in self.first or 'asked' in self.first
            # Each warning is two messages. If either one is lost, the plan throws the gust out.
            lost = tried and ('arrived' not in self.first or self.sent > self.arrived)
            reasons, unchecked = broken_rules(self.settings, rows['samples'], rows['events'],
                                              switch_shared_us, stopped, lost, self.measured,
                                              list(self.batteries.values()))
        self.flight.write(rows)
        self.flight.event('gust_mark', 'computer', detail=json.dumps(reasons),
                          gust_number=gust_number)
        for rule in unchecked:
            self.flight.event('rule_not_checked', 'computer', detail=rule,
                              gust_number=gust_number)
        fields['discard_reason'] = reasons[0] if reasons else None
        self.fields = fields
        self.gust, self.first, self.batteries = None, {}, {}   # nothing carries over
        self.queue = DelayQueue(0)       # a late warning must not reach the next gust

    def log_fields(self):
        return dict(self.fields)

    # ---------- moving warnings, on the flight's thread ----------

    def _move_warnings(self):
        while self.wanted:
            what, *values = self.wanted.popleft()
            if what == 'set_up':
                self.routes.set_up(*values)
            elif what == 'scout':
                gust = self.gust
                if not gust:
                    continue             # the gust ended before this could be sent
                self.first.setdefault('asked', self.flight.now_us())
                warning = dataclasses.replace(unpack(values[0]),
                                              gust_number=gust['gust_number'])
                self.routes.scout_warns(self._new_times(warning, self._scout_clock().device_us))
            else:
                # Sent means the moment it was made, like the scout's. The event's arrival
                # time says when it really went to the radio, after its hold.
                made_us = unpack(values[0]).sent_time_ms * 1000
                self._note('sent', 'computer', None, made_us, values[0])
                self.routes.send_reference(values[0])
        for data in self.queue.take_ready(self.flight.now_us() / 1000):
            self._release(data)

    def _scout_clock(self):
        return self.flight.drones['scout'].clock

    def _new_times(self, warning, change):
        return pack(dataclasses.replace(
            warning, hit_time_ms=change(warning.hit_time_ms * 1000) / 1000,
            sent_time_ms=change(warning.sent_time_ms * 1000) / 1000))

    def _routed(self, name, role, clock_ms, data):
        """A step of a warning's trip, told to us by an app on a drone."""
        gust = self.gust                 # rig/ can end the gust from its own thread at any time
        if not gust or gust['warning'] == 'none':
            return
        d = self.flight.drones[role]
        when = d.clock.live_us(clock_ms * 1000)
        when = self.flight.now_us() if when is None else when
        if gust['warning'] == 'scout':
            # The scout only knows its own clock and its own count of gusts. From here
            # on, a scout warning looks exactly like a reference warning.
            try:
                warning = dataclasses.replace(unpack(data), gust_number=gust['gust_number'])
                data = self._new_times(warning, self._scout_clock().live_us)
            except ValueError as why:       # a garbled message is no reason to land
                self.flight.event('warning_broken', role, detail=str(why))
                return
        if name == 'made':
            self._note('sent', d, clock_ms * 1000, when, data)
        elif name == 'arrived':
            self._note('arrived', d, clock_ms * 1000, when, data)
            self.queue.put(data, when / 1000)      # the added delay counts from here
        else:
            self.flight.event('warning_passed_on', d, clock_ms * 1000, when, None, 'follower')

    def _note(self, step, sender, sender_us, shared_us, data):
        warning = unpack(data)
        self.sent += step == 'sent'
        self.arrived += step == 'arrived'
        self.first.setdefault(step, shared_us)     # the update comes later and doesn't count
        self.flight.event('warning_' + step, sender, sender_us, shared_us,
                          json.dumps(warning.__dict__), 'follower')

    def _release(self, data):
        warning, now = unpack(data), self.flight.now_us()
        follower = self.flight.drones['follower']
        x = follower.reading['x_m'] if follower.reading else follower_spot(self.settings)[0]
        arrival = estimate(self.settings, warning, x, now / 1000)
        if 'released' not in self.first:
            self.first['released'] = now
            self.first['predicted'] = None if arrival.time_ms is None else arrival.time_ms * 1000
        self.flight.event('warning_released', follower, None, now, arrival.why_not, 'follower')
        if self.on_warning:
            self.flight._outside(self.on_warning, warning, arrival)
