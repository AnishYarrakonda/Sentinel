"""Draws results.json: python -m benchmarks.public_flights.chart"""

import json
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from benchmarks.public_flights.run import group_errors, middle_winds

HERE = os.path.dirname(__file__)
INK, FAINT = '#191919', '#666666'
LOOKS = {'network': ('#257de0', 'o', 'Small network'),
         'tuned': ('#f47230', 's', 'Tuned physics formula'),
         'straight': ('#00b894', '^', 'Straight-line fit, same inputs as the network')}
NAMES = {'L1': 'L1 adaptive', 'NF': 'Neural-Fly', 'NF-C': 'Neural-Fly (constant)',
         'NF-T': 'Neural-Fly (transfer)', 'baseline': 'Baseline', 'indi': 'INDI'}


def panel(ax, rows, title, name):
    groups, _ = group_errors(rows, 'network')
    errors = {m: group_errors(rows, m)[1] for m in LOOKS}
    where = range(len(groups))[::-1]
    for shift, (method, (color, mark, label)) in zip((0.2, 0, -0.2), LOOKS.items()):
        ax.scatter(errors[method], [y + shift for y in where], s=65, color=color, marker=mark, label=label, zorder=2,
                   edgecolor='white', linewidth=1.5)
        ax.axvline(errors[method].mean(), color=color, lw=1, ls=(0, (4, 3)), zorder=0)
    ax.set_yticks(where, [name(g) for g in groups], color=INK)
    ax.set_ylim(-0.6, len(groups) - 0.4)
    ax.set_xlim(0, 1)
    ax.set_xlabel('Typical error in the wind (m/s). Smaller is better', color=FAINT)
    ax.set_title(title, loc='left', fontsize=11, color=INK)
    ax.grid(axis='x', color='#eeeeee')
    for y in where[1:]:
        ax.axhline(y + 0.5, color='#eeeeee', lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, colors=FAINT)
    for side in ax.spines.values():
        side.set_visible(False)


def main():
    with open(os.path.join(HERE, 'results.json')) as f:
        rows = [r for r in json.load(f)['rows'] if r['history_ms'] == 100]
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 5.4), dpi=160)
    panel(left, middle_winds([r for r in rows if r['test'] == 'new_wind']),
          'Main question: a wind strength it never trained on\n(each row: that strength left out)',
          lambda g: g + ' m/s')
    panel(right, [r for r in rows if r['test'] == 'new_flight'],
          'Easier: a new flight, at wind strengths it trained on\n(each row: that controller left out)',
          lambda g: NAMES[g])
    handles, labels = left.get_legend_handles_labels()
    fig.legend(handles, labels, loc='upper left', ncols=3, frameon=False, bbox_to_anchor=(0.01, 0.945))
    fig.suptitle("Side check on other people's drone flights. Not SENTINEL data.", x=0.015, ha='left',
                 fontsize=14, color=INK)
    fig.text(0.015, 0.015, 'Flights: Neural-Fly, O\'Connell, Shi and others, Science Robotics 2022, '
             'doi:10.1126/scirobotics.abm6597. True wind = fan setting, no wind sensor.\n'
             'Dashed lines: averages. 100 ms of readings. Each dot averages 5 repeats '
             '(different checking flights and starting numbers).', fontsize=8.5, color=FAINT)
    fig.tight_layout(rect=(0, 0.07, 1, 0.92))
    fig.savefig(os.path.join(HERE, 'results.png'))


if __name__ == '__main__':
    main()
