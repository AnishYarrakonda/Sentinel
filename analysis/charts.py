"""Draws the charts. Every chart made from pretend data says SIMULATED DATA across it."""

import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

from analysis.gust_table import GRID  # noqa: E402
from analysis.results import LEARNING, PID, key, main_spacing, near_spacing  # noqa: E402

COLOR = {'none': '#257de0', 'scout': '#f47230', 'reference': '#00b894'}    # checked for color blindness
SHAPE = {'none': 'o', 'scout': 's', 'reference': '^'}
WARNINGS = ('none', 'scout', 'reference')
WARNING_NAMES = {'none': 'No warning', 'scout': 'Scout warning', 'reference': 'Reference warning'}
INK, SOFT, GRID_INK = '#191919', '#666666', '#e4e4e4'
WIND = LinearSegmentedColormap.from_list('wind map', ['#257de0', '#efefef', '#ec4647'])

plt.rcParams.update({'font.size': 10, 'axes.edgecolor': SOFT, 'axes.labelcolor': INK,
                     'text.color': INK, 'xtick.color': SOFT, 'ytick.color': SOFT,
                     'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': True,
                     'grid.color': GRID_INK, 'axes.axisbelow': True, 'axes.titlesize': 11,
                     'legend.frameon': False})


class Charts:
    def __init__(self, out, stamp=None):
        self.out, self.stamp, self.made = out, stamp, []
        os.makedirs(out, exist_ok=True)

    def save(self, figure, name):
        if self.stamp:
            size = figure.get_size_inches()
            figure.text(0.5, 0.5, self.stamp, ha='center', va='center', color='#c00000', alpha=0.2,
                        rotation=np.degrees(np.arctan2(size[1], size[0])),
                        fontsize=min(4.6 * size[0], 60), fontweight='bold', zorder=100)
        figure.savefig(os.path.join(self.out, name + '.png'), dpi=160)
        plt.close(figure)
        self.made.append(name + '.png')


def _legend(figure, handles, labels, y=0.90, columns=3):
    figure.legend(handles, labels, loc='upper left', bbox_to_anchor=(0.01, y), ncol=columns)


def draw_groups(charts, results):
    gusts, s = results.primary, main_spacing(results.settings)
    table = {r['group']: r for r in results.group_table()}
    means, draws = results.means, results.draws['gusts']
    figure, axes = plt.subplots(1, len(gusts), figsize=(3.2 * len(gusts) + 1, 4.4), sharey=True)
    handles = {}
    for ax, gust in zip(np.atleast_1d(axes), gusts):
        for c, tests in enumerate((PID, LEARNING)):
            for w, test in enumerate(tests):
                group = (test, gust, 0, s)
                if group not in means:
                    continue
                low, high = np.percentile(draws[group], [2.5, 97.5])
                kind = WARNINGS[w]
                x = c + (w - 1) * 0.24
                handles[kind] = ax.errorbar(
                    x, means[group], [[means[group] - low], [high - means[group]]],
                    fmt=SHAPE[kind], color=COLOR[kind], ms=8, lw=2, capsize=0)
                ax.annotate('%.1f' % means[group], (x, high), xytext=(0, 4), ha='center',
                            textcoords='offset points', fontsize=8.5)
        ax.set_xticks([0, 1], ['PID', 'Learning'])
        ax.set_xlim(-0.55, 1.55)
        ax.grid(axis='x', visible=False)
        ax.set_title(gust)
    np.atleast_1d(axes)[0].set_ylim(bottom=0)      # once, because the panels share it
    np.atleast_1d(axes)[0].set_ylabel('Average path deviation (cm)')
    figure.suptitle('How far the follower strayed, by controller and warning', x=0.01, ha='left')
    _legend(figure, list(handles.values()), [WARNING_NAMES[k] for k in handles], 0.95)
    figure.text(0.01, 0.01, 'Lines show 95%% intervals. %d to %d valid gusts in each group.' % (
        min(r['valid_gusts'] for r in table.values()), max(r['valid_gusts'] for r in table.values())),
        color=SOFT, fontsize=8.5)
    figure.tight_layout(rect=(0, 0.03, 1, 0.89))
    charts.save(figure, '1_average_deviation')


def draw_benefits(charts, results):
    wanted = [r for r in results.answers if r['unit'] in ('%', '% points')
              and not r['question'].startswith('Spacing')]
    names = list(dict.fromkeys(r['question'] for r in wanted))
    if not names:
        return
    figure, axes = plt.subplots(1, 2, figsize=(12.5, 0.42 * len(names) + 1.9), sharey=True)
    for ax, measure in zip(axes, ('average deviation', 'peak deviation')):
        for how, shift, color, shape in (('gusts', -0.14, COLOR['none'], 'o'),
                                         ('flights', 0.14, COLOR['scout'], 's')):
            rows = {r['question']: r for r in wanted
                    if r['measure'] == measure and r['redrawn_by'] == how}
            for i, name in enumerate(names):
                r = rows.get(name)
                if r:
                    ax.plot([r['low'], r['high']], [i + shift] * 2, color=color, lw=2)
                    ax.plot(r['answer'], i + shift, shape, color=color, ms=6,
                            label={'gusts': 'Error bars by gust (approved plan)',
                                   'flights': 'Error bars by whole flight (proposed)'}[how]
                            if i == 0 else None)
        ax.axvline(0, color=INK, lw=1)
        ax.set_title('Average deviation (main measure)' if ax is axes[0] else 'Peak deviation (beside it)')
        ax.grid(axis='y', visible=False)
    figure.supxlabel('Improvement in percent (for "minus" rows, the difference in percentage points)',
                     fontsize=10)
    axes[0].set_yticks(range(len(names)), names)
    axes[0].tick_params(axis='y', labelcolor=INK)
    axes[0].invert_yaxis()
    figure.suptitle('How much each change helped, with 95% intervals', x=0.01, ha='left')
    handles, labels = axes[0].get_legend_handles_labels()
    top = 1 - 0.55 / figure.get_size_inches()[1]
    _legend(figure, handles, labels, 1 - 0.28 / figure.get_size_inches()[1], 2)
    figure.tight_layout(rect=(0, 0, 1, top))
    charts.save(figure, '2_improvements')


def draw_delay(charts, results):
    rows = results.delays
    if len(rows) < 3:
        return
    figure, ax = plt.subplots(figsize=(7.5, 4.8))
    for name, shift in (('scout', 0), ('reference', 10)):
        part = [r for r in rows if r['warning'] == name]
        if not part:
            continue
        x = np.array([r['added_delay_ms'] for r in part])
        y, low, high = (np.array([r[k] for r in part])
                        for k in ('benefit_cm', 'low_by_gusts', 'high_by_gusts'))
        ax.errorbar(x + shift, y, [y - low, high - y], fmt=SHAPE[name] + ('-' if name == 'scout' else ''),
                    color=COLOR[name], lw=2, ms=8, label=WARNING_NAMES[name])
    ax.axhline(0, color=INK, lw=1)
    c = results.crossing
    if c and np.isfinite(c['crossing']):
        ax.plot(c['crossing'], 0, 'D', color=INK, ms=8)
        ax.annotate('crosses 0 at %.0f ms' % c['crossing'], (c['crossing'], 0), xytext=(6, 10),
                    textcoords='offset points')
    if not results.settings.is_unknown('analysis.predicted_crossing_ms'):
        guess = results.settings.get('analysis.predicted_crossing_ms')
        near = results.settings.get('analysis.crossing_within_ms')
        ax.axvspan(guess - near, guess + near, color='#dedede', zorder=0,
                   label='Predicted crossing, ±%d ms' % near)
    ax.set_xlabel('Added delay (ms)')
    ax.set_ylabel('Benefit over no warning (cm)')
    figure.suptitle('A later warning helps less (%s, learning controller)' % rows[0]['gust_type']
                    if c and c['slope'] < 0 else 'Benefit against delay (%s, learning controller)'
                    % rows[0]['gust_type'], x=0.01, ha='left')
    ax.legend(loc='upper right')
    figure.text(0.01, 0.01, 'Above 0 the warning helps. Below 0 it hurts. Lines show 95% intervals.',
                color=SOFT, fontsize=8.5)
    figure.tight_layout(rect=(0, 0.03, 1, 1))
    charts.save(figure, '3_benefit_by_delay')


def draw_spacing(charts, results):
    settings, means, draws = results.settings, results.means, results.draws['gusts']
    if settings.is_unknown('analysis.delay_sweep_gust'):
        return
    gust = settings.get('analysis.delay_sweep_gust')
    spots = [near_spacing(settings), main_spacing(settings)]
    if any((t, gust, 0, d) not in means for t in LEARNING for d in spots):
        return
    figure, ax = plt.subplots(figsize=(6.5, 4.4))
    for w, test in enumerate(LEARNING):
        kind = WARNINGS[w]
        for i, d in enumerate(spots):
            group, x = (test, gust, 0, d), i + (w - 1) * 0.2
            low, high = np.percentile(draws[group], [2.5, 97.5])
            ax.errorbar(x, means[group], [[means[group] - low], [high - means[group]]], ms=8, lw=2,
                        fmt=SHAPE[kind], color=COLOR[kind], label=WARNING_NAMES[kind] if not i else None)
            ax.annotate('%.1f' % means[group], (x, high), xytext=(0, 4), ha='center',
                        textcoords='offset points', fontsize=8.5)
    ax.set_xticks([0, 1], ['%.2f m apart' % d for d in spots])
    ax.set_xlim(-0.5, 1.5)
    ax.set_ylim(bottom=0)
    ax.grid(axis='x', visible=False)
    ax.set_ylabel('Average path deviation (cm)')
    figure.suptitle('Spacing between scout and follower (%s, learning controller)' % gust,
                    x=0.01, ha='left')
    figure.tight_layout(rect=(0, 0, 1, 0.90))
    _legend(figure, *ax.get_legend_handles_labels(), y=0.94)
    charts.save(figure, '4_spacing')


def draw_time(charts, results, rows, curves):
    gusts, s = results.primary, main_spacing(results.settings)
    figure, axes = plt.subplots(2, len(gusts), figsize=(3.4 * len(gusts) + 1, 6), sharex=True,
                                sharey='col', squeeze=False)
    for r, tests in enumerate((PID, LEARNING)):
        for c, gust in enumerate(gusts):
            ax = axes[r][c]
            for kind, test in zip(WARNINGS, tests):
                part = [curves[i] for i, row in enumerate(rows)
                        if i in curves and key(row) == (test, gust, 0, s)]
                if part:
                    ax.plot(GRID, np.mean(part, axis=0), color=COLOR[kind], lw=2,
                            label=WARNING_NAMES[kind])
            ax.axvline(0, color=SOFT, lw=1, ls=':')
            ax.set_title('%s, %s' % (('PID', 'Learning')[r], gust))
            if r:
                ax.set_xlabel('Seconds after flaps open')
        axes[r][0].set_ylabel('Deviation (cm)')
    for ax in axes[0]:
        ax.set_ylim(bottom=0)
    figure.suptitle('What an average gust looks like', x=0.01, ha='left')
    _legend(figure, *axes[0][0].get_legend_handles_labels(), y=0.965)
    figure.tight_layout(rect=(0, 0, 1, 0.93))
    charts.save(figure, '5_error_over_time')


def draw_outcomes(charts, results):
    table = results.outcome_table()
    figure, ax = plt.subplots(figsize=(8.5, 0.27 * len(table) + 1.7))
    y = np.arange(len(table))
    bad = np.array([r['stop_or_tilt_limit_percent'] for r in table])
    ax.hlines(y, [r['low'] for r in table], [r['high'] for r in table], color=COLOR['none'], lw=2)
    ax.plot(bad, y, 'o', color=COLOR['none'], ms=7, label='Safety stop or tilt limit, 95% interval')
    ax.plot([r['thrown_out_percent'] for r in table], y, '|', color=INK, ms=11, mew=2,
            label='Thrown out for any reason')
    ax.axvline(100 * results.settings.get('analysis.max_discard_share'), color=SOFT, ls=':',
               label='Refly the whole group above this')
    ax.set_yticks(y, [r['group'] for r in table], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(left=0)
    ax.grid(axis='y', visible=False)
    ax.set_xlabel('Percent of gusts tried')
    figure.suptitle('Gusts that went wrong, by condition', x=0.01, ha='left')
    height = figure.get_size_inches()[1]
    _legend(figure, *ax.get_legend_handles_labels(), y=1 - 0.28 / height)
    figure.tight_layout(rect=(0, 0, 1, 1 - 0.55 / height))
    charts.save(figure, '6_stops_and_discards')


# ---------- Phase 0 ----------

def draw_phase0(charts, result):
    maps, settings = result['maps'], result['settings']
    flat = {}
    for r in maps:
        flat.setdefault((r['fan_pattern'], r['fan_percent'], r['z_m']), []).append(r)
    flat = {k: v for k, v in flat.items()
            if len({r['x_m'] for r in v}) > 1 and len({r['y_m'] for r in v}) > 1}
    if flat:
        columns = min(3, len(flat))
        lines = -(-len(flat) // columns)
        figure, axes = plt.subplots(lines, columns, squeeze=False,
                                    figsize=(4.1 * columns + 0.8, 2.6 * lines + 0.6))
        most = max(r['wind_m_s'] for r in maps)
        for ax in axes.flat[len(flat):]:
            ax.set_visible(False)
        for ax, ((pattern, percent, z), part) in zip(axes.flat, sorted(flat.items(), key=str)):
            xs, ys = (sorted({r[n] for r in part}) for n in ('from_flaps_m', 'y_m'))
            grid = np.full((len(ys), len(xs)), np.nan)
            for r in part:
                grid[ys.index(r['y_m']), xs.index(r['from_flaps_m'])] = r['wind_m_s']
            picture = ax.pcolormesh(xs, ys, np.ma.masked_invalid(grid), cmap=WIND, vmin=0, vmax=most,
                                    shading='nearest')
            ax.set_title('%s, %s%% speed, %.2f m high' % (pattern, percent, z), fontsize=9.5)
            ax.set_xlabel('Meters from the flaps')
            ax.set_ylabel('Meters sideways')
            ax.grid(False)
        figure.suptitle('Wind maps, seen from above', x=0.01, ha='left')
        figure.tight_layout(rect=(0, 0, 0.92, 0.98))
        bar = figure.colorbar(picture, cax=figure.add_axes((0.935, 0.15, 0.012, 0.65)))
        bar.set_label('Wind (m/s)')
        charts.save(figure, 'wind_maps')

    travel = [r for r in result['travel'] if 'travel_ms' in r]
    if travel:
        figure, ax = plt.subplots(figsize=(7, 4.4))
        for gust, color, shape in zip(sorted({r['gust_type'] for r in travel}),
                                      ('#257de0', '#f47230', '#00b894', '#6a4ce2'), 'os^D'):
            part = [r for r in travel if r['gust_type'] == gust
                    and abs(r['z_m'] - settings.get('positions.follower_height_m')) < 0.05]
            if part:
                ax.errorbar([r['from_flaps_m'] for r in part], [r['travel_ms'] for r in part],
                            [r['travel_spread_ms'] for r in part], fmt=shape + '-', color=color,
                            lw=2, ms=7, label=gust)
        ax.set_xlabel('Meters from the flaps, at the follower height')
        ax.set_ylabel('Time after the flap switch (ms)')
        ax.set_ylim(bottom=0)
        ax.legend()
        figure.suptitle('When the gust arrives', x=0.01, ha='left')
        figure.text(0.01, 0.01, 'Lines show one standard deviation from gust to gust.', color=SOFT,
                    fontsize=8.5)
        figure.tight_layout(rect=(0, 0.03, 1, 1))
        charts.save(figure, 'travel_time')

    if result['drift']:
        table = result['drift']
        paths = sorted({r['path'] for r in table})
        winds = list(dict.fromkeys((r['fan_pattern'], r['fan_percent']) for r in table))
        figure, axes = plt.subplots(1, len(paths), figsize=(2.9 * len(paths) + 1.4,
                                                          0.38 * len(winds) + 1.6), sharex=True,
                                    sharey=True, squeeze=False)
        for ax, path in zip(axes[0], paths):
            for r in table:
                if r['path'] == path:
                    y = winds.index((r['fan_pattern'], r['fan_percent']))
                    ax.barh(y, r['drift_cm'], height=0.55, color='#257de0')
                    ax.errorbar(r['drift_cm'], y, xerr=r['spread_cm'], color=INK, lw=1.5)
            ax.set_title(path)
            ax.set_xlabel('Average drift (cm)')
            ax.grid(axis='y', visible=False)
        axes[0][0].set_yticks(range(len(winds)), [p if not w else '%s, %s%%' % (p, w) for p, w in winds])
        axes[0][0].invert_yaxis()
        figure.suptitle('Drift by path, wind and fan pattern (black: lap-to-lap spread)', x=0.01, ha='left')
        figure.tight_layout()
        charts.save(figure, 'drift')

    if result['battery']:
        figure, ax = plt.subplots(figsize=(7, 4.2))
        ax.plot([r['battery_v'] for r in result['battery_gusts']],
                [r['peak_cm'] for r in result['battery_gusts']], 'o', color='#84b9f3', ms=5,
                label='One gust')
        ax.plot([r['battery_v'] for r in result['battery']], [r['peak_cm'] for r in result['battery']],
                's', color='#1757ac', ms=8, label='Average')
        if 'battery.min_usable_v' in result['suggest']:
            ax.axvspan(result['suggest']['battery.min_usable_v'],
                       result['suggest']['battery.max_usable_v'], color='#dedede', zorder=0,
                       label='Suggested range')
        ax.invert_xaxis()
        ax.set_ylim(bottom=0)
        ax.set_xlabel('Battery (V), full on the left')
        ax.set_ylabel('Peak deviation (cm)')
        ax.legend()
        figure.suptitle('Where the drone behaves the same as its battery drains', x=0.01, ha='left')
        figure.tight_layout()
        charts.save(figure, 'battery')


def draw_main(charts, results, rows, curves):
    draw_groups(charts, results)
    draw_benefits(charts, results)
    draw_delay(charts, results)
    draw_spacing(charts, results)
    draw_time(charts, results, rows, curves)
    draw_outcomes(charts, results)
