"""Which fans run, and how fast.

Fans are named by row and column: R1C1 is the top left one seen from the
front, R5C7 the bottom right one. The patterns are drawn in shared/settings.toml.
"""

from shared.settings import SettingWrong


def fan_name(row, column):
    return 'R%dC%d' % (row, column)


def all_fans(settings):
    return [fan_name(row, column) for row in range(1, settings.get('fans.rows') + 1)
            for column in range(1, settings.get('fans.columns') + 1)]


def fan_speeds(settings, pattern, percent, rows_off=()):
    """The speed of every fan, such as {'R1C1': 60, ...}.

    rows_off is for the lopsided gust: it turns whole rows off on top of the pattern.
    """
    rows, columns = settings.get('fans.rows'), settings.get('fans.columns')
    drawing = settings.get('fan_patterns.' + pattern)
    if len(drawing) != rows or any(len(line) != columns or set(line) - set('#.')
                                   for line in drawing):
        raise SettingWrong('fan_patterns.%s has to be %d lines of %d signs, # or .'
                           % (pattern, rows, columns))
    speeds = {fan_name(row, column): percent if sign == '#' and row not in rows_off else 0
              for row, line in enumerate(drawing, 1) for column, sign in enumerate(line, 1)}
    if 0 in speeds.values() and not settings.get('fans.stops_at_zero'):
        raise SettingWrong('The one-fan check found that 0 percent does not stop a fan, so a '
                           'pattern with fans off needs their power switched off. This program '
                           "can't do that.")
    return speeds


def fans_by_pico(settings):
    """{1: ['R1C1', 'R2C1', ...], ...} in the order of the Pico's pins."""
    return {number: [fan_name(row, column) for column in columns
                     for row in range(1, settings.get('fans.rows') + 1)]
            for number, columns in enumerate(settings.get('picos.columns'), 1)}
