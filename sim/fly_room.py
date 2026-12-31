"""One pretend flight in the pretend room, checked and drawn from above.

    python -m sim.fly_room --path ellipse

It checks all four paths against the room, flies one pretend gust session with the real
flight code, and saves a picture next to the log. The sizes of the furniture and the room's
length are guesses, and the flight is made up. Never use any of this as data or a result.
"""

import argparse
import json
import os
import tempfile

from flight.gust_session import drone_plans, pretend_fitted, pretend_flight
from rig.plan import GustPlan, make_plan
from shared.coordinates import flap_distance_from_x
from shared.gust_log import read
from shared.settings import Settings
from sim.room import STATIONS, in_the_way, look_at, move_needed, room_boxes, station_spot
from sim.run_gust import sim_settings

PATHS = ('line', 'circle', 'ellipse', 'helix')
STAMP, STAMP_SIZE = 'PRETEND DATA', 60
COLOR = {'scout': '#257de0', 'follower': '#d9480f'}
# Names that need to move over to stay readable, in meters
NAME_MOVED = {'desk': (0, 0.22), 'cooler': (-0.45, 0)}
FILL = {'wall': '#3a3a3a', 'fan wall': '#8a6d46', 'furniture': '#ecebe7'}


def report(settings, as_it_is=False):
    """What the room does to every path, as lines to print."""
    limit = settings.get('limits.land_if_off_spot_m')
    lines, blocked = [], set()
    for path in PATHS:
        own = settings.changed({'run.path': path})
        plans = drone_plans(own)
        for role, plan in plans.items():
            seen = look_at(own, plan, as_it_is)
            lines.append('%s, %s: %.2f m left to the %s, even if it is already %.2f m off its spot'
                         % (path, role, seen['room_left_m'], seen['nearest'], limit))
            for (number, part), view in seen['views'].items():
                if view['by']:
                    blocked.add(number)
                    lines.append('    base station %d, %s: the %s blocks %.0f%% of it '
                                 '(%.0f%% counting drift)'
                                 % (number, part, ' and '.join(view['by']), 100 * view['blocked'],
                                    100 * view['blocked_if_drifted']))
    for number in STATIONS:
        if number not in blocked:
            lines.append('Base station %d sees everything on all four paths.' % number)
            continue
        ways = []
        for axis, words in (('up', '%.2f m higher'),
                            ('middle', '%.2f m closer to the middle of the room')):
            moves = [move_needed(own, drone_plans(own), number, axis, as_it_is)
                     for own in (settings.changed({'run.path': p}) for p in PATHS)]
            if None not in moves:
                ways.append(words % max(moves))
        lines.append('With these guesses, base station %d is blocked. It would see everything %s.'
                     % (number, ' or '.join(ways) or 'only from another spot'))
    return lines


def draw_room(ax, settings):
    """The walls, the furniture and the fan wall from above. x is the distance from the flaps."""
    from matplotlib.patches import Rectangle
    boxes = room_boxes(settings)

    def across(x):
        return flap_distance_from_x(settings, x)

    for box in boxes:
        low = across(box.low[0]), box.low[1]
        size = [high - start for high, start in zip(box.high[:2], box.low[:2])]
        guess = box.kind == 'furniture'
        ax.add_patch(Rectangle(low, *size, facecolor=FILL[box.kind], lw=1,
                               edgecolor='#777777' if guess else 'none',
                               linestyle='--' if guess else '-'))
        if guess:
            x, y = low[0] + size[0] / 2, low[1] + size[1] / 2
            dx, dy = NAME_MOVED.get(box.name, (0, 0))
            ax.text(x + dx, y + dy, box.name, ha='center', va='center', color='#555555',
                    fontsize=9)
    ax.text(-0.42, 0, 'fan wall', rotation=90, ha='center', va='center')
    ax.annotate('wind', (0.75, -0.72), xytext=(0.05, -0.72), va='center', color='#555555',
                arrowprops={'arrowstyle': '->', 'color': '#555555'})
    far = settings.get('room.far_wall_from_flaps_m')
    ax.text(far - 0.12, -0.8, 'far wall (guess)', rotation=90, ha='center', va='center',
            color='#555555')
    corner = settings.get('room.cooler_corner_from_flaps_m')
    ax.text((corner + far) / 2, 1.1, 'dashed: guessed sizes. So is\n'
            'the shape past the corner', ha='center', va='center', color='#555555')
    ax.text(0.5, 0.5, STAMP, transform=ax.transAxes, ha='center', va='center', rotation=24,
            fontsize=STAMP_SIZE, weight='bold', color='black', alpha=0.12, zorder=10)
    ax.set_xlabel('meters from the closed flaps')
    ax.set_ylabel('meters from the middle of the fan wall')
    ax.set_aspect('equal')
    ax.autoscale_view()
    ax.spines[['top', 'right']].set_visible(False)


def draw(log_folder, file):
    """The room from above, with where both drones went in this pretend log."""
    if 'SIM' not in os.path.basename(os.path.normpath(log_folder)):
        raise ValueError('this only draws pretend flights, and %s is not one' % log_folder)
    import matplotlib
    matplotlib.use('Agg')          # draw to a file, no window
    import matplotlib.pyplot as plt
    with open(os.path.join(log_folder, 'settings_used.json')) as f:
        settings = Settings(json.load(f))
    boxes = room_boxes(settings)

    def across(x):
        return flap_distance_from_x(settings, x)

    figure, ax = plt.subplots(figsize=(12, 9))
    draw_room(ax, settings)
    plans = drone_plans(settings)
    for number in STATIONS:
        station = station_spot(settings, number)
        for role, plan in plans.items():
            blocked = in_the_way(boxes, station, plan.path.start)
            ax.plot([across(station[0]), across(plan.path.start[0])],
                    [station[1], plan.path.start[1]], lw=1.4, zorder=2,
                    color='#c92a2a' if blocked else '#2b8a3e', ls=':' if blocked else '-')
        ax.plot(across(station[0]), station[1], 's', ms=12, color='#1f2a37', zorder=4)
        side = 1 if station[1] > 0 else -1       # write it outside the nearest wall
        ax.annotate('base station %d' % number, (across(station[0]), station[1]),
                    xytext=(0, 30 * side), textcoords='offset points', weight='bold',
                    ha='right' if side > 0 else 'center', va='center')

    samples = read(log_folder, 'samples')
    for role, color in COLOR.items():
        mine = [r for r in samples if r['drone'] == role and r['x_m'] and r['y_m']]
        ax.plot([across(float(r['x_m'])) for r in mine], [float(r['y_m']) for r in mine],
                color=color, lw=2, zorder=3)
        center = plans[role].center
        ax.annotate(role, (across(center[0]), center[1]), xytext=(0, 24),
                    textcoords='offset points', ha='center', color=color, weight='bold')

    for color, style, words in (('#2b8a3e', '-', 'base station sees the start of the path'),
                                ('#c92a2a', ':', 'something blocks its view')):
        ax.plot([], [], color=color, ls=style, label=words)
    for role, color in COLOR.items():
        ax.plot([], [], color=color, lw=2, label='where the pretend %s went' % role)
    ax.legend(loc='upper center', bbox_to_anchor=(0.5, -0.07), ncol=2, frameon=False)
    ax.set_title('%s: the room from above, %s path, everything simulated'
                 % (STAMP, settings.get('run.path')), loc='left', weight='bold')
    figure.savefig(file, dpi=160, bbox_inches='tight', facecolor='white')
    plt.close(figure)
    return file


def main(words=None):
    parser = argparse.ArgumentParser(description='A pretend flight in the pretend room.')
    parser.add_argument('--path', choices=PATHS, default='line')
    parser.add_argument('--gusts', type=int, default=1, help='how many good gusts to fly')
    parser.add_argument('--out', default='sim_runs', help='folder for the log and the picture')
    parser.add_argument('--check-only', action='store_true', help='skip the flight and picture')
    parser.add_argument('--as-it-is', action='store_true',
                        help='check with the things that should be moved still there')
    args = parser.parse_args(words)
    print('PRETEND DATA. The furniture and the room length are guesses. Not a result.')
    print('The white cabinet is left out until its new spot is measured. It can block a station.')
    settings = sim_settings({'run.path': args.path, 'flight.phase_0_page_approved': True,
                             'wind_sensor.kind': 'rev_p'})     # only in this pretend copy
    print('\n'.join(report(settings, args.as_it_is)))
    if args.check_only:
        return 0
    with tempfile.TemporaryDirectory() as scratch:
        plan = GustPlan.create(os.path.join(scratch, 'plan.json'),
                               make_plan(settings, 'main', args.gusts // 18 + 1,
                                         used_for='pretend'))
        ended, log, _, _ = pretend_flight(settings, plan, args.out, args.gusts,
                                          pretend_fitted(args.out), 'room')
    print('Session over: %s. %d good gusts.' % (ended[0], ended[2].good))
    print('Picture saved as %s' % draw(log.folder, os.path.join(log.folder,
                                                                'room_from_above.png')))
    return 0 if ended[2].good >= args.gusts else 1


if __name__ == '__main__':
    raise SystemExit(main())
