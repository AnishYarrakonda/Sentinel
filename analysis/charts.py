"""Draws the charts. It only draws numbers that are already in the tables.

Colors always mean the same thing: gray is no warning, blue is the scout,
orange is the reference. Pretend data gets SIMULATED DATA across every chart.
"""

import os
from collections import Counter

import matplotlib
matplotlib.use('Agg')          # draw to files, no window
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

INK, SOFT, GRID = '#191919', '#666666', '#e4e4e4'
COLOR = {'none': '#8a8a8a', 'scout': '#257de0', 'reference': '#f47230'}
NAME = {'none': 'no warning', 'scout': 'scout warning', 'reference': 'reference warning',
        'pid': 'PID', 'learning': 'learning controller'}
# The project spec asks for blue where the wind is weak and red where it is strong.
WIND = LinearSegmentedColormap.from_list('wind', ['#257de0', '#efefef', '#ec4647'])

plt.rcParams.update({'font.size': 10, 'axes.edgecolor': '#b5b5b5', 'axes.labelcolor': SOFT,
                     'xtick.color': SOFT, 'ytick.color': SOFT, 'text.color': INK,
                     'axes.spines.top': False, 'axes.spines.right': False,
                     'axes.titlesize': 11, 'axes.titleweight': 'bold', 'axes.titlelocation': 'left',
                     'legend.frameon': False})


class Charts:
    def __init__(self, folder, stamp):
        """stamp: words printed across every chart, or ''."""
        self.folder, self.stamp, self.made = folder, stamp, []

    def save(self, figure, name):
        if self.stamp:
            figure.text(0.5, 0.5, self.stamp, ha='center', va='center', rotation=24,
                        fontsize=30, weight='bold', color='#000000', alpha=0.13, zorder=100)
        file = os.path.join(self.folder, name + '.png')
        figure.savefig(file, dpi=160, bbox_inches='tight', facecolor='white')
        plt.close(figure)
        self.made.append(file)

    def bars(self, ax, places, rows, color, label=None):
        """Dots with their error bars. rows hold value, low and high."""
        value = np.array([r['value'] for r in rows])
        low, high = (np.array([r[k] for r in rows]) for k in ('low', 'high'))
        ax.errorbar(places, value, yerr=[value - low, high - value], fmt='o', ms=7, lw=2,
                    capsize=0, color=color, markeredgecolor='white', label=label, zorder=3)

    def averages(self, rows, outcome, title):
        """Average error in every main condition, one panel per controller."""
        figure, panels = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
        for ax, controller in zip(panels, ('pid', 'learning')):
            mine = [r for r in rows if r['controller'] == controller and r['delay_ms'] == 0
                    and r['spacing'] == 'main']
            gusts = sorted({r['gust'] for r in mine})
            for shift, warning in zip((-0.2, 0, 0.2), ('none', 'scout', 'reference')):
                these = [r for r in mine if r['warning'] == warning]
                self.bars(ax, [gusts.index(r['gust']) + shift for r in these], these,
                          COLOR[warning], NAME[warning])
            ax.set_xticks(range(len(gusts)), gusts)
            ax.set_xlim(-0.5, len(gusts) - 0.5)
            ax.set_title(NAME[controller])
            ax.grid(axis='y', color=GRID, lw=0.8)
            ax.set_ylim(bottom=0)
        panels[0].set_ylabel('%s (cm), lower is better' % outcome)
        panels[0].legend(loc='upper left')
        figure.suptitle(title, x=0.07, ha='left', weight='bold', y=1.02)
        self.save(figure, 'main_' + outcome.split()[0])

    def benefits(self, estimates):
        """Percent benefit of each warning, all three gust types together."""
        wanted = [(w, c, '%s_%s_percent' % (w, c)) for c in ('pid', 'learning')
                  for w in ('scout', 'reference')]
        found = {e['name']: e for e in estimates}
        rows = [(w, c, found[n]) for w, c, n in wanted if n in found]
        if not rows:
            return
        figure, ax = plt.subplots(figsize=(7.5, 3))
        for y, (warning, controller, r) in enumerate(reversed(rows)):
            ax.plot([r['low'], r['high']], [y, y], lw=2, color=COLOR[warning], zorder=2)
            ax.plot(r['value'], y, 'o', ms=8, color=COLOR[warning], markeredgecolor='white')
            ax.text(r['value'], y + 0.22, '%.0f%%' % r['value'], ha='center', color=INK)
        ax.set_yticks(range(len(rows)), ['%s, %s' % (NAME[w], NAME[c])
                                         for w, c, _ in reversed(rows)])
        ax.axvline(0, color=SOFT, lw=1)
        ax.set_ylim(-0.5, len(rows) - 0.3)
        ax.set_xlabel('error removed compared with no warning (%), line is the 95% interval')
        ax.set_title('How much each warning helps')
        ax.grid(axis='x', color=GRID, lw=0.8)
        self.save(figure, 'benefit')

    def delays(self, estimates, crossings, gust):
        """Benefit against added delay."""
        found = {e['name']: e for e in estimates}

        def line(warning):
            rows = [(int(n.split('_')[1][:-2]), e) for n, e in found.items()
                    if n.startswith(warning + '_') and n.endswith('ms_cm')]
            return sorted(rows, key=lambda r: r[0])
        scout, reference = line('scout'), line('reference')
        if len(scout) < 2:
            return
        figure, ax = plt.subplots(figsize=(8, 4.2))
        x = [d for d, _ in scout]
        ax.fill_between(x, [e['low'] for _, e in scout], [e['high'] for _, e in scout],
                        color=COLOR['scout'], alpha=0.15, lw=0)
        ax.plot(x, [e['value'] for _, e in scout], '-o', color=COLOR['scout'], lw=2, ms=7,
                markeredgecolor='white', label=NAME['scout'])
        self.bars(ax, [d + 8 for d, _ in reference], [e for _, e in reference],
                  COLOR['reference'], NAME['reference'])
        main = next((c for c in crossings if c['main_method']), None)
        if main and np.isfinite(main['crossing_ms']):
            ax.annotate('stops helping at about %.0f ms\n(95%% interval %.0f to %.0f)' % (
                main['crossing_ms'], main['low_ms'], main['high_ms']), (main['crossing_ms'], 0),
                xytext=(0, 45), textcoords='offset points', ha='center', color=INK,
                arrowprops={'arrowstyle': '-', 'color': SOFT})
        ax.axhline(0, color=SOFT, lw=1)
        ax.set_xlabel('added delay (ms)')
        ax.set_ylabel('benefit (cm), above 0 helps')
        ax.set_title('Benefit of a warning as it gets older (%s, learning controller)' % gust)
        ax.grid(axis='y', color=GRID, lw=0.8)
        ax.legend(loc='upper right')
        self.save(figure, 'delay')

    def shares(self, estimates):
        rows = [e for e in estimates if e['name'].startswith('share_') and np.isfinite(e['value'])]
        if not rows:
            return
        figure, ax = plt.subplots(figsize=(7.5, 2.2))
        for y, r in enumerate(rows):
            top = r['high'] if np.isfinite(r['high']) else ax.get_xlim()[1]
            ax.plot([r['low'], top], [y, y], lw=2, color=COLOR['scout'])
            ax.plot(r['value'], y, 'o', ms=8, color=COLOR['scout'], markeredgecolor='white')
            ax.text(r['value'], y + 0.2, '%.0f%%' % r['value'], ha='center')
        ax.set_yticks(range(len(rows)), [NAME[r['name'][6:]] for r in rows])
        ax.set_ylim(-0.5, len(rows) - 0.3)
        ax.axvline(100, color=SOFT, lw=1)
        ax.set_xlabel("scout's benefit as a share of the reference warning's benefit (%)")
        ax.set_title('How much of the possible benefit the scout gets')
        ax.grid(axis='x', color=GRID, lw=0.8)
        self.save(figure, 'share')

    def spacing(self, estimates):
        found = {e['name']: e for e in estimates}
        figure, ax = plt.subplots(figsize=(6, 3.6))
        for shift, w in ((-0.1, 'scout'), (0.1, 'reference')):
            rows = [(i, found['%s_%s_percent' % (w, s)]) for i, s in enumerate(('near', 'main'))
                    if '%s_%s_percent' % (w, s) in found]
            if len(rows) < 2:
                plt.close(figure)
                return
            self.bars(ax, [i + shift for i, _ in rows], [r for _, r in rows], COLOR[w], NAME[w])
        ax.set_xticks([0, 1], ['0.75 m apart', '1.5 m apart'])
        ax.set_xlim(-0.5, 1.5)
        ax.axhline(0, color=SOFT, lw=1)
        ax.set_ylabel('error removed (%)')
        ax.set_title('Does it matter how far ahead the scout is?')
        ax.grid(axis='y', color=GRID, lw=0.8)
        ax.legend(loc='upper left', bbox_to_anchor=(1, 1))
        self.save(figure, 'spacing')

    def progress(self, rows):
        """Valid gusts so far against the target. Shows no results."""
        figure, ax = plt.subplots(figsize=(8, 0.24 * len(rows) + 1.4))
        for y, r in enumerate(reversed(rows)):
            ax.barh(y, r['valid'], height=0.65, color='#257de0')
            ax.text(r['valid'] + 1, y, '%d' % r['valid'], va='center', fontsize=8, color=SOFT)
        ax.axvline(rows[0]['target'], color=INK, lw=1)
        ax.set_yticks(range(len(rows)), [r['condition'] for r in reversed(rows)], fontsize=8)
        ax.set_xlabel('valid gusts. The line is the target')
        ax.set_title('Valid gusts so far')
        self.save(figure, 'progress')

    def discards(self, rows):
        """Share of gusts thrown out in each condition."""
        rows = [r for r in rows if r['tried']]
        figure, ax = plt.subplots(figsize=(8, 0.24 * len(rows) + 1.4))
        for y, r in enumerate(reversed(rows)):
            ax.barh(y, r['discarded_percent'], height=0.65, color='#8a8a8a')
        ax.set_yticks(range(len(rows)), [r['condition'] for r in reversed(rows)], fontsize=8)
        ax.set_xlabel('gusts thrown out (%)')
        ax.set_title('Thrown-out gusts in each condition')
        ax.grid(axis='x', color=GRID, lw=0.8)
        self.save(figure, 'discards')

    # ---------- Phase 0 ----------

    def maps(self, rows):
        """One wind map per fan pattern, all on the same color scale."""
        groups = {}
        for r in rows:
            groups.setdefault((r['fan_pattern'], r['fan_percent'], r['z_m']), []).append(r)
        for key, mine in list(groups.items()):
            # Single spots, such as the wind check, aren't part of a map. They would leave holes.
            sides = Counter(r['from_flaps_m'] for r in mine)
            groups[key] = mine = [r for r in mine if sides[r['from_flaps_m']] > 1]
            if len({r['from_flaps_m'] for r in mine}) < 2:
                del groups[key]
        if not groups:
            return
        across = min(2, len(groups))
        down = -(-len(groups) // across)
        figure, panels = plt.subplots(down, across, figsize=(5.2 * across, 2.6 * down),
                                      squeeze=False, layout='constrained')
        top = max(r['wind_m_s'] for r in rows)
        for ax in panels.flat[len(groups):]:
            ax.axis('off')
        for ax, ((pattern, percent, z), mine) in zip(panels.flat, sorted(groups.items())):
            xs = sorted({r['from_flaps_m'] for r in mine})
            ys = sorted({r['y_m'] for r in mine})
            grid = np.full((len(ys), len(xs)), np.nan)
            for r in mine:
                grid[ys.index(r['y_m']), xs.index(r['from_flaps_m'])] = r['wind_m_s']
            picture = ax.pcolormesh(xs, ys, grid, cmap=WIND, vmin=0, vmax=top, shading='nearest')
            ax.set_title('%s, %g%%, %.2f m high' % (pattern.replace('_', ' '), percent, z))
            ax.set_xlabel('distance from the flaps (m)')
            ax.set_ylabel('to the side (m)')
        figure.colorbar(picture, ax=panels, label='wind (m/s)', shrink=0.8)
        self.save(figure, 'phase0_wind_maps')

    def travel(self, rows, height, side=0.0):
        rows = [r for r in rows if abs(r['z_m'] - height) < 0.02 and r['gusts']
                and abs(r['y_m'] - side) < 0.02]
        if len(rows) < 2:
            return
        figure, ax = plt.subplots(figsize=(7, 3.8))
        colors = dict(zip(sorted({r['gust_type'] for r in rows}),
                          ('#257de0', '#f47230', '#00b894', '#6a4ce2')))
        for gust, color in colors.items():
            mine = [r for r in rows if r['gust_type'] == gust]
            ax.errorbar([r['from_flaps_m'] for r in mine], [r['travel_ms'] for r in mine],
                        yerr=[r['travel_spread_ms'] for r in mine], fmt='-o', lw=2, ms=7,
                        color=color, markeredgecolor='white', label=gust)
        ax.set_xlabel('distance from the flaps (m)')
        ax.set_ylabel('time after the flaps open (ms)')
        ax.set_title('When the gust arrives (line shows the spread from gust to gust)')
        ax.set_ylim(bottom=0)
        ax.grid(axis='y', color=GRID, lw=0.8)
        if len(colors) > 1:
            ax.legend()
        self.save(figure, 'phase0_travel_time')

    def drift(self, rows):
        if not rows:
            return
        paths = sorted({r['path'] for r in rows})
        winds = sorted({(r['fan_percent'], r['fan_pattern']) for r in rows})
        figure, panels = plt.subplots(1, len(paths), figsize=(2.7 * len(paths), 3.6), sharey=True,
                                      squeeze=False)
        for ax, path in zip(panels[0], paths):
            for r in rows:
                if r['path'] == path:
                    ax.errorbar(winds.index((r['fan_percent'], r['fan_pattern'])), r['drift_cm'],
                                yerr=r['lap_spread_cm'], fmt='o', lw=2, ms=7, color='#257de0',
                                markeredgecolor='white')
            ax.set_xticks(range(len(winds)), ['%s %g%%' % (p.replace('_', ' '), f) if f else p
                                              for f, p in winds], rotation=60, ha='right')
            ax.set_xlim(-0.6, len(winds) - 0.4)
            ax.set_ylim(bottom=0)
            ax.set_title(path)
            ax.grid(axis='y', color=GRID, lw=0.8)
        panels[0][0].set_ylabel('drift (cm), line is the lap spread')
        self.save(figure, 'phase0_drift')

    def battery(self, rows, answer):
        if not rows:
            return
        figure, panels = plt.subplots(2, 1, figsize=(7, 5.4), sharex=True)
        volts = [r['battery_v'] for r in rows]
        for ax, column, label in ((panels[0], 'peak_cm', 'peak error (cm)'),
                                  (panels[1], 'highest_motor', 'highest motor command')):
            ax.plot(volts, [r[column] for r in rows], 'o', ms=6, color='#257de0',
                    markeredgecolor='white')
            ax.set_ylabel(label)
            ax.set_ylim(bottom=0)
            ax.grid(axis='y', color=GRID, lw=0.8)
        panels[1].set_ylim(0, 72000)
        panels[1].axhline(65535, color=SOFT, lw=1)
        panels[1].text(max(volts), 65535, 'motors at full power', ha='left', va='bottom',
                       color=SOFT, fontsize=8)
        if answer:
            for ax in panels:
                ax.axvline(answer['min_usable_v'], color=INK, lw=1)
            panels[0].text(answer['min_usable_v'], panels[0].get_ylim()[1],
                           ' usable above %.2f V' % answer['min_usable_v'], va='top', ha='right')
        panels[1].set_xlabel('battery before the gust (V). Time runs left to right')
        panels[1].invert_xaxis()
        panels[0].set_title('Does the drone get worse as the battery drains?')
        self.save(figure, 'phase0_battery')
