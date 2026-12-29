"""The follower's controller for T1 to T6. The flight code talks to this file.

    follower = FollowerController(settings, fitted)
    follower.on_reading(row, now_ms)              every reading from the follower
    follower.on_warning(warning, arrival_ms)      every warning, after the delay queue
    follower.command(spot, spot_speed, now_ms)    the position to send right now
    follower.reset(now_ms)                        once per gust, after its 4 s window

All times are shared time in ms. The drone flies on its own standard PID in every
test. T1 to T3 send it the path. T4 to T6 also add the learning part's lean.
T2, T3, T5 and T6 also add the warning's lean. Nothing here touches a radio.
"""

import math

from control.learning import LearningPart, world_lean
from control.pid import command_to_send
from control.warning_response import WarningResponse
from shared.settings import controller_and_warning


def still_needed(learned, brace):
    """How much of the learned lean to add when the warning is already leaning.

    Both can answer the same gust. Adding them up would push the drone twice as
    hard as the wind does, so the learning part only fills in what is missing.
    The warning's own lean is never touched, so it stays the same as with PID.
    """
    if learned * brace <= 0:
        return learned             # opposite directions, or one of them is zero
    return math.copysign(max(0.0, abs(learned) - abs(brace)), learned)


class FollowerController:
    def __init__(self, settings, fitted=None, on_event=None):
        """on_event(name, now_ms, detail) gets every reset and every switch-off, to log them."""
        self.settings = settings
        self.name, kind = controller_and_warning(settings)
        # No warning in this test means there is no warning code to go wrong.
        self.bracing = WarningResponse(settings) if kind != 'none' else None
        self.learning = None
        if self.name == 'learning':
            if fitted is None:
                raise ValueError('the learning controller needs its fitted file')
            self.learning = LearningPart(settings, fitted)
        self.on_event = on_event or (lambda name, now_ms, detail: None)
        self.told_off = None
        self.extra_lean = (0.0, 0.0)

    def on_reading(self, row, now_ms):
        """row uses the samples.csv names. now_ms is when the drone took the reading."""
        if self.learning is None:
            return
        def number(name):           # an empty box is a broken reading, never a zero
            value = row[name]
            return math.nan if value is None else float(value)
        lean = world_lean(number('roll_deg'), number('pitch_deg'), number('yaw_deg'))
        self.learning.read(now_ms, (number('vx_m_s'), number('vy_m_s')), lean)

    def on_warning(self, warning, arrival_ms):
        """arrival_ms is None when the arrival time can't be trusted. Then nothing is added."""
        if self.bracing:
            self.bracing.warn(warning, arrival_ms)

    def command(self, spot, spot_speed, now_ms):
        brace = self.bracing.lean_deg(now_ms) if self.bracing else 0.0
        learned = self.learning.lean_deg(now_ms) if self.learning else (0.0, 0.0)
        if self.learning and self.learning.off_because != self.told_off:
            self.told_off = self.learning.off_because
            if self.told_off:
                self.on_event('learning_off', now_ms, self.told_off)
        self.extra_lean = (still_needed(learned[0], brace) + brace, learned[1])
        return command_to_send(self.settings, spot, spot_speed, self.extra_lean)

    def reset(self, now_ms):
        """Back to the saved starting state, so one gust can't change the next.

        PID has nothing to reset here, but it is called at the same moment in
        every test, so the timing can't favor one controller. The old warning goes
        too. Without that, a new warning with the same gust number would be ignored.
        """
        if self.bracing:
            self.bracing.forget()
        moved = self.learning.moved() if self.learning else 0.0
        was_off = self.told_off
        if self.learning:
            self.learning.reset(now_ms)
        self.told_off = None
        self.on_event('controller_reset', now_ms, 'controller %s, learned numbers had moved %.4f, '
                      'was off: %s' % (self.name, moved, was_off or 'no'))


class ResetGate:
    """Says if the next gust may start. The gust program keeps this, not the follower.

    It is separate so the follower never learns when a gust is about to start.
    """

    def __init__(self, settings):
        self.settle_ms = settings.get('learning.settle_after_reset_s') * 1000
        self.reset_ms = None

    def was_reset(self, now_ms):
        self.reset_ms = now_ms

    def may_start_gust(self, now_ms):
        """True once per reset, and only after the drone had time to settle."""
        if self.reset_ms is None or now_ms - self.reset_ms < self.settle_ms:
            return False
        self.reset_ms = None       # used up: the next gust needs its own reset
        return True
