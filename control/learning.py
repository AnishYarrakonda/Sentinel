"""The learning controller: PID plus a learned guess of what pushes the drone.

It is based on Lamb et al. (arXiv 2310.09502). control/README.md says what we
took from the paper, what we simplified and what we changed.

Every reading:
  1. Features. A tiny network turns the drone's speed into 8 numbers, plus a
     constant 1. The network is trained once, then never changes.
  2. Push guess = features x learned numbers, in m/s2 along x and y.
  3. Speed guess. From the lean and the push guess, work out how fast the drone
     should be going now. If it is really going faster or slower, the push guess
     was wrong, so nudge the learned numbers.
  4. Lean just enough the other way to cancel the push guess.

Step 3 uses the drone's real lean. So when a warning makes it lean, the learning
part knows the drone moved because of the lean and doesn't mistake it for wind.

Safety: the lean has a hard limit, and anything strange turns this part off for
the rest of the gust. Then the drone flies on plain PID.
"""

import json
import math

import numpy as np

from control.pid import push_from_lean
from estimator.small_net import SmallNet

FEATURE_CURVES = ['tanh', 'logsig', 'tanh']     # the same as the paper


def features(net, speed_xy):
    """The 8 network features and a constant 1. Also works on whole columns of data.

    The lean is left out on purpose. The lean is our own output, so if the push
    guess depended on it, the controller would be chasing itself.
    """
    out = net.run(speed_xy)
    return np.concatenate([out, np.ones(out.shape[:-1] + (1,))], axis=-1)


def world_lean(roll_deg, pitch_deg, yaw_deg):
    """Lean along the room's x and y. In our logs + pitch pushes the drone forward, + roll right."""
    yaw = math.radians(yaw_deg)
    ahead, left = pitch_deg, -roll_deg
    return (ahead * math.cos(yaw) - left * math.sin(yaw),
            ahead * math.sin(yaw) + left * math.cos(yaw))


class LearningPart:
    def __init__(self, settings, fitted):
        """fitted is what control/train.py saved: the network and the starting numbers."""
        get = settings.get
        self.net = SmallNet.from_dict(fitted['net'])
        self.start = np.array(fitted['start'], float)        # 9 features x 2 directions
        if self.start.shape != (get('learning.layer_sizes')[-1] + 1, 2):
            raise ValueError('the fitted file does not match learning.layer_sizes')
        self.most = get('learning.max_lean_deg')
        self.rate = get('learning.learn_rate')
        self.pull = get('learning.speed_pull')
        self.ignore = get('learning.ignore_below_m_s')
        self.forget = get('learning.forget_per_s')
        self.max_push = get('learning.max_push_m_s2')
        self.max_limit_ms = get('learning.max_time_at_limit_ms')
        self.fade_ms = get('learning.fade_ms')
        self.max_age_ms = get('controller.max_reading_age_ms')
        self.lean = (0.0, 0.0)
        self.fade_from, self.fade_start = (0.0, 0.0), None
        self._start_over()

    def _start_over(self):
        self.learned = self.start.copy()
        self.speed_guess = None
        self.last_ms = None          # time of the last reading
        self.at_limit_since = None
        self.off_because = self.off_ms = None
        self.wanted = None           # the lean it wants, once it has seen two readings

    def reset(self, now_ms):
        """Back to the saved starting numbers. The old lean fades out, so nothing jumps."""
        self.fade_from, self.fade_start = self.lean, now_ms
        self._start_over()

    def moved(self):
        """How far the learned numbers are from their start. 0 means exactly there."""
        return float(np.abs(self.learned - self.start).max())

    def turn_off(self, now_ms, why):
        if self.off_because is None:
            self.off_because, self.off_ms = why, now_ms
            self.fade_from, self.fade_start = self.lean, now_ms

    def read(self, now_ms, speed_xy, lean_xy):
        """Learn from one reading. now_ms is when the drone took it."""
        if self.off_because:
            return
        if not all(math.isfinite(v) for v in (now_ms, *speed_xy, *lean_xy)):
            return self.turn_off(self.last_ms if self.last_ms is not None else 0.0,
                                 'broken_reading')
        if self.last_ms is not None and now_ms <= self.last_ms:
            return                   # an old or repeated reading teaches nothing
        gap = None if self.last_ms is None else now_ms - self.last_ms
        self.last_ms = now_ms
        speed = np.array(speed_xy, float)
        phi = features(self.net, speed)
        if gap is None:
            self.speed_guess = speed
            return
        if gap > self.max_age_ms:
            return self.turn_off(now_ms, 'readings_stopped')
        step = gap / 1000
        miss = speed - self.speed_guess
        # Small misses are just wobble. Ignoring them keeps the start the same for every gust.
        learn_from = np.sign(miss) * np.maximum(np.abs(miss) - self.ignore, 0)
        self.learned += step * (self.rate * np.outer(phi / (phi @ phi), learn_from)
                                - self.forget * (self.learned - self.start))
        push = phi @ self.learned
        if not np.isfinite(push).all() or np.abs(push).max() > self.max_push:
            return self.turn_off(now_ms, 'learned_push_too_big')
        lean_push = np.array([push_from_lean(a) for a in lean_xy])
        self.speed_guess = self.speed_guess + step * (lean_push + push + self.pull * miss)

        wanted = [-math.degrees(math.atan(p / 9.81)) for p in push]
        size = math.hypot(*wanted)
        if size > self.most:         # shrink both, so the direction stays right
            wanted = [w * self.most / size for w in wanted]
            self.at_limit_since = now_ms if self.at_limit_since is None else self.at_limit_since
            if now_ms - self.at_limit_since > self.max_limit_ms:
                return self.turn_off(now_ms, 'stuck_at_limit')
        else:
            self.at_limit_since = None
        self.wanted = tuple(wanted)

    def lean_deg(self, now_ms):
        """Extra lean along x and y right now. Never more than the limit."""
        if not self.off_because and self.last_ms is not None \
                and not now_ms - self.last_ms <= self.max_age_ms:
            self.turn_off(now_ms, 'readings_stopped')
        goal = self.wanted if self.wanted and not self.off_because else (0.0, 0.0)
        if self.fade_start is not None:
            left = 1 - (now_ms - self.fade_start) / self.fade_ms
            if 0 < left <= 1:
                goal = tuple(left * a + (1 - left) * b for a, b in zip(self.fade_from, goal))
            else:
                self.fade_start = None
        self.lean = goal
        return goal


def load_fitted(file):
    if file == 'none':
        raise SystemExit('STOPPED: the learning controller has no fitted file yet. Make one with '
                         'control/train.py and put its name in learning.fitted_file.')
    with open(file) as f:
        return json.load(f)
