"""Where does a drone end up in the pretend room when something goes wrong?

    python -m sim.trouble --path ellipse

It flies both pretend drones with the real safety code, breaks one of them at several
moments of a lap, and notes where it lands or what it touches first. Each case runs in still
air, and again with the gust hitting at that moment and never stopping. The second one is the
worst case: normally the flaps close and the fans stop.

The furniture, the wind, the push and how the drones move are guesses. This finds problems to
think about. It says nothing about how likely they are, and it is never data or a result.
"""

import argparse
import math
import os
from collections import namedtuple

from flight.flight import Flight, run
from flight.gust_session import drone_plans
from flight.pretend import PretendDrone, PretendTime
from shared.coordinates import flap_distance_from_x
from shared.settings import PATHS
from sim.room import gap_to, half_size, room_boxes
from sim.run_gust import sim_settings
from sim.wind import FanWall
from sim.world import World

ROLES = ('scout', 'follower')
LISTEN_S = 6
AIRS = ('still air', 'endless gust')

# end: the last spot, or where it touched something. hit: what it touched, or None.
# slid_m: how far sideways that is from where the trouble began.
Ending = namedtuple('Ending', 'case role air start end hit dropped slid_m')


def push(direction):
    def break_it(trouble):
        settings, drone = trouble.settings, trouble.drone
        strength = settings.get('sim.trouble.push_m_s2')
        drone.push = [strength * d for d in direction]
        trouble.after(settings.get('sim.trouble.push_s'), lambda: setattr(drone, 'push', [0.0] * 3))
    return break_it


def no_radio(trouble):
    trouble.drone.radio = False


def no_radio_no_app(trouble):
    trouble.drone.landing = None
    trouble.drone.radio = False


CASES = {
    'lands early (ENTER)': lambda trouble: trouble.flight.land('someone pressed ENTER'),
    'pushed downwind': push((1, 0, 0)),
    'pushed at the fans': push((-1, 0, 0)),
    'pushed to the cooler side': push((0, 1, 0)),
    'pushed to the desk side': push((0, -1, 0)),
    'loses its radio': no_radio,
    'loses its radio, without our landing app': no_radio_no_app,
    'loses Lighthouse': lambda trouble: setattr(trouble.drone, 'blind', True),
}


def endless_gust(settings, now_us=lambda: 0):
    """wind(position) with the flaps open and the air moving everywhere downwind of them."""
    world = World(settings, 1)
    wall = FanWall(world)
    for row, column in wall.percent:
        wall.set_fan(row, column, settings.get('run.fan_percent'))
    wall.move_flaps(1)

    def wind(at):
        world.now_us = 60_000_000 + now_us()      # long after the flaps opened
        return wall.wind_vector(flap_distance_from_x(settings, at[0]), *at[1:])
    return wind


class Trouble:
    """One pretend flight in which one drone gets into trouble."""

    def __init__(self, settings, case, role, air, share_of_lap):
        self.settings, self.case, self.role, self.air = settings, case, role, air
        self.time = PretendTime()
        plans = drone_plans(settings)
        self.drones = {r: PretendDrone(self.time, '%s %.3f' % (r, share_of_lap), plan.floor_spot,
                                       motion=settings)
                       for r, plan in plans.items()}
        self.drone = self.drones[role]
        self.flight = Flight(settings, self.drones, plans, self.time.now_us, lambda _: None)
        plan = plans[role]
        self.begins_s = plan.path_start_s + share_of_lap * plan.path.lap_seconds
        self.boxes, self.half = room_boxes(settings), half_size(settings)
        self.start = self.hit = None
        self.later = []
        self.time.things.append(self)

    def after(self, seconds, action):
        self.later.append((self.flight.seconds() + seconds, action))

    def tick(self):
        """The pretend clock calls this 500 times a second."""
        if not self.flight.flying:
            return
        seconds = self.flight.seconds()
        if self.start is None and seconds >= self.begins_s:
            self.start = tuple(self.drone.position)
            if self.air == 'endless gust':
                wind = endless_gust(self.settings, self.time.now_us)
                for drone in self.drones.values():
                    drone.wind = wind
            CASES[self.case](self)
        for item in [i for i in self.later if i[0] <= seconds]:
            self.later.remove(item)
            item[1]()
        if self.start and self.hit is None:
            self._look_for_a_hit()

    def _look_for_a_hit(self):
        spot = tuple(self.drone.position)
        other = next(d for r, d in self.drones.items() if r != self.role)
        name = next((box.name for box in self.boxes if gap_to(box, spot) < self.half), None)
        if math.dist(spot, other.position) < 2 * self.half:
            name = 'other drone'
        if name:
            self.hit = name, spot

    def fly(self):
        def listened():
            return self.time.now_us() >= LISTEN_S * 1e6
        run(self.flight, listened, self.time.sleep)
        problems = self.flight.problems_before_takeoff(5_000_000)
        if problems:
            raise RuntimeError('the pretend drones refuse to fly: ' + '. '.join(problems))
        self.flight.take_off()
        run(self.flight, None, self.time.sleep)
        name, end = self.hit or (None, tuple(self.drone.position))
        return Ending(self.case, self.role, self.air, self.start, end, name,
                      self.drone.dropped_from is not None, math.dist(self.start[:2], end[:2]))


def try_all(settings, cases=tuple(CASES), airs=AIRS, roles=ROLES):
    moments = settings.get('sim.trouble.moments')
    return [Trouble(settings, case, role, air, n / moments).fly()
            for air in airs for case in cases for role in roles for n in range(moments)]


def report(endings):
    """One line for each case, drone and kind of air."""
    lines = []
    for air in AIRS:
        lines.append(air.upper())
        for case in CASES:
            for role in ROLES:
                mine = [e for e in endings if (e.case, e.role, e.air) == (case, role, air)]
                if not mine:
                    continue
                hits = [e.hit for e in mine if e.hit]
                words = ['up to %.2f m sideways' % max(e.slid_m for e in mine)]
                if hits:
                    words.append('touches something in %d of %d tries (%s)'
                                 % (len(hits), len(mine), ', '.join(sorted(set(hits)))))
                drops = sum(e.dropped for e in mine)
                if drops:
                    words.append('its motors stop in the air in %d of %d' % (drops, len(mine)))
                lines.append('  %s, %s: %s' % (case, role, '. '.join(words)))
    return lines


def draw(settings, endings, file):
    """The room from above, once for each kind of air, with every ending in it."""
    import matplotlib
    matplotlib.use('Agg')          # draw to a file, no window
    import matplotlib.pyplot as plt
    from sim.fly_room import COLOR, STAMP, draw_room
    figure, panels = plt.subplots(1, 2, figsize=(22, 7.6), sharey=True)
    for ax, air in zip(panels, AIRS):
        draw_room(ax, settings)
        for e in (e for e in endings if e.air == air):
            x, y = zip(*((flap_distance_from_x(settings, s[0]), s[1]) for s in (e.start, e.end)))
            ax.plot(x, y, color=COLOR[e.role], lw=0.8, alpha=0.5, zorder=5)
            mark = 'X' if e.hit else 'v' if e.dropped else 'o'
            ax.plot(x[1], y[1], mark, color=COLOR[e.role], ms=9 if e.hit else 7, zorder=6,
                    markeredgecolor='white')
        ax.set_title(air, loc='left', weight='bold')
    for role in ROLES:
        panels[0].plot([], [], color=COLOR[role], lw=3, label=role)
    for mark, words in (('o', 'landed'), ('v', 'motors stopped in the air'),
                        ('X', 'touched something')):
        panels[0].plot([], [], mark, color='#555555', ms=9, label=words)
    figure.legend(*panels[0].get_legend_handles_labels(), loc='lower center', ncol=5,
                  frameon=False)
    figure.suptitle('%s: where a drone ends up after trouble on the %s path, with guessed '
                    'furniture and wind' % (STAMP, settings.get('run.path')), weight='bold')
    figure.savefig(file, dpi=130, bbox_inches='tight', facecolor='white')
    plt.close(figure)
    return file


def main(words=None):
    parser = argparse.ArgumentParser(description='Where pretend drones end up after trouble.')
    parser.add_argument('--path', choices=PATHS, default='line')
    parser.add_argument('--out', default='sim_runs', help='folder for the picture')
    args = parser.parse_args(words)
    print('PRETEND DATA. The room, the wind and the motion are guesses. Not a result.')
    settings = sim_settings({'run.path': args.path})
    endings = try_all(settings)
    print('\n'.join(report(endings)))
    os.makedirs(args.out, exist_ok=True)
    print('Picture saved as %s' % draw(settings, endings, os.path.join(
        args.out, 'SIM-trouble_%s.png' % args.path)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
