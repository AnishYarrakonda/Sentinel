"""A 5 cm step to one side and back, again and again, in still air. Item 13a of the Phase 0 page.

    python -m flight.fly_path --pretend --phase0 steps

The follower hovers, and the spot it is told to hold jumps toward the fans and back. The log
then shows how long it takes from a new command to a new lean:

    events.csv    step_sent: when the new spot went to the radio, and how far it moved
    samples.csv   command_pitch_deg: the lean the drone's own controller asks for
                  pitch_deg: the lean it really has

It jumps along x, because that is the way a warning makes the drone lean.
"""

from flight.flight import Flight
from flight.paths import Plan
from shared.coordinates import follower_spot
from shared.settings import SettingWrong


class StepLaps:
    """One lap is: wait on the far spot, then wait at home. It waits at home once before."""

    def __init__(self, center, step_m, hold_s):
        self.start = center
        self.far = (center[0] - step_m, *center[1:])
        self.hold_s, self.lap_seconds = hold_s, 2 * hold_s

    def spot(self, seconds, laps):
        if seconds >= self.time_for(laps):
            return self.start
        return self.far if int(seconds // self.hold_s) % 2 else self.start

    def time_for(self, laps):
        return self.hold_s + laps * self.lap_seconds


class StepPlan(Plan):
    def __init__(self, settings, center, steps):
        get = settings.get
        step_m, hold_s = get('phase0_flight.step_m'), get('phase0_flight.step_hold_s')
        if steps < 1 or not 0 < hold_s:
            raise SettingWrong('The steps recording needs at least 1 step and a wait above 0 s')
        if not 0 < abs(step_m) < get('limits.skip_if_off_before_gust_m'):
            raise SettingWrong('phase0_flight.step_m has to stay under %g m, or the jump itself '
                               'looks like drift' % get('limits.skip_if_off_before_gust_m'))
        super().__init__(settings, center, steps, path=StepLaps(center, step_m, hold_s))

    def speed(self, seconds, step=0.01):
        """The spot jumps and then stands still. Measured the usual way, a jump would look like a
        huge speed, and the computer would aim far ahead of it."""
        if self.on_path(seconds):
            return (0.0, 0.0, 0.0)
        return super().speed(seconds, step)


class StepFlight(Flight):
    """Writes down when each new spot really went to the radio. That can be up to 20 ms after
    the plan says so, and the delay is counted from there."""

    sent = None

    def send(self, d, command, *values):
        now = self.now_us()
        ok = super().send(d, command, *values)
        if ok and d.on_path and command == d.link.fly_to:
            x = values[0][0]
            if self.sent is not None and x != self.sent:
                self.event('step_sent', 'computer', None, now, '%+.3f m' % (x - self.sent),
                           d.role)
            self.sent = x
        return ok


def step_plans(settings, steps):
    return {'follower': StepPlan(settings, follower_spot(settings), steps)}
