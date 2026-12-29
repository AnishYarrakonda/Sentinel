"""The baseline: the drone's own standard PID controller.

We don't write a PID for the drone. It already has one, and both of our
controllers fly on it. This file does three things:

1. check_drone_pid()   makes sure a drone's PID settings are the ones we recorded.
2. command_to_send()   turns "fly here, and lean this much extra" into the one
                       kind of command the standard PID listens to: a position.
3. PidCopy             a copy of the drone's math, only for the simulator.

How the drone's PID works (Bitcraze firmware 2026.08, position_controller_pid.c):

    wanted speed = position_kp x (commanded position - position)
    lean         = speed_kp x (wanted speed - speed) + speed_ki x (sum of speed error)

So a commanded position that is 1 cm further away makes it lean 0.5 degrees more
(0.01 x 2 x 25). That is how an extra lean gets in without new code on the drone.
"""

import math

# Our setting names, and the names the drone uses for the same numbers.
DRONE_NAMES = {
    'position_kp': ['posCtlPid.xKp', 'posCtlPid.yKp'],
    'position_ki': ['posCtlPid.xKi', 'posCtlPid.yKi'],
    'position_kd': ['posCtlPid.xKd', 'posCtlPid.yKd'],
    'speed_kp': ['velCtlPid.vxKp', 'velCtlPid.vyKp'],
    'speed_ki': ['velCtlPid.vxKi', 'velCtlPid.vyKi'],
    'speed_kd': ['velCtlPid.vxKd', 'velCtlPid.vyKd'],
    'max_speed_m_s': ['posCtlPid.xVelMax', 'posCtlPid.yVelMax'],
    'max_lean_deg': ['posCtlPid.rLimit', 'posCtlPid.pLimit'],
}
STANDARD_PID = 1      # what the drone's "stabilizer.controller" says for PID


def check_drone_pid(settings, read_drone):
    """List everything that differs from the recorded PID. Empty means all good.

    read_drone(name) returns one setting read from the drone. Run this on the
    ground before every flight, because a changed setting changes the baseline.
    """
    problems = []
    if int(float(read_drone('stabilizer.controller'))) != STANDARD_PID:
        problems.append('the drone is not using its standard PID controller')
    for ours, names in DRONE_NAMES.items():
        wanted = settings.get('pid.' + ours)
        for name in names:
            found = float(read_drone(name))
            if not abs(found - wanted) < 1e-4:
                problems.append('%s is %g on the drone, but we recorded %g' % (name, found, wanted))
    return problems


def lean_to_shift_m(settings, lean_deg):
    """How far to move the commanded position to get this much extra lean."""
    return lean_deg / (settings.get('pid.position_kp') * settings.get('pid.speed_kp'))


def command_to_send(settings, spot, spot_speed, extra_lean_deg=(0.0, 0.0)):
    """The position to send to the drone, as (x, y, z).

    spot, spot_speed   where the path says the drone should be now, and how fast
    extra_lean_deg     extra lean that pushes it toward +x and +y

    Keep logging and checking against `spot`, never against what this returns.
    """
    lead_s = 1 / settings.get('pid.position_kp') if settings.get('controller.lead_the_path') else 0
    shift = [lean_to_shift_m(settings, lean) for lean in extra_lean_deg] + [0.0]
    return tuple(s + v * lead_s + extra for s, v, extra in zip(spot, spot_speed, shift))


class PidCopy:
    """The drone's sideways PID, for one direction. Used by the simulator only."""

    def __init__(self, settings):
        self.get = settings.get
        self.sums = [0.0, 0.0]
        self.last = [None, None]

    def _pid(self, which, group, wanted, measured, limit, step_s):
        error = wanted - measured
        last = measured if self.last[which] is None else self.last[which]
        self.last[which] = measured
        # The drone caps this sum at 5000, which these flights never get near.
        self.sums[which] += error * step_s
        out = (self.get('pid.%s_kp' % group) * error
               + self.get('pid.%s_ki' % group) * self.sums[which]
               - self.get('pid.%s_kd' % group) * (measured - last) / step_s)
        return max(-limit, min(limit, out))

    def lean_deg(self, command_m, position_m, speed_m_s, step_s=0.01):
        """The lean the drone would choose. Plus pushes it toward plus."""
        # The drone lets both parts go 10 percent over, then caps the lean itself.
        wanted_speed = self._pid(0, 'position', command_m, position_m,
                                 1.1 * self.get('pid.max_speed_m_s'), step_s)
        most = self.get('pid.max_lean_deg')
        lean = self._pid(1, 'speed', wanted_speed, speed_m_s, 1.1 * most, step_s)
        return max(-most, min(most, lean))


def push_from_lean(lean_deg):
    """Leaning turns part of the lift sideways: this much acceleration, in m/s2."""
    return 9.81 * math.tan(math.radians(lean_deg))
