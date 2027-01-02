"""Reads settings.toml and hands out one setting at a time.

    settings = load()
    settings.get('limits.land_if_off_spot_m')     -> 0.3
    settings.get('room.far_wall_from_flaps_m')    -> stops: nobody measured it yet

Always use get(). It is what keeps an unknown value from being used by mistake.
"""

import copy
import json
import os

try:
    import tomllib
except ImportError:
    raise SystemExit('This needs Python 3.11 or newer. Try: uv run --python 3.12 ...')

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'settings.toml')
# across: a line across the wind. The other four are in Addendum 1.
PATHS = ('line', 'circle', 'ellipse', 'helix', 'across')


class SettingUnknown(Exception):
    """The setting exists, but nobody has measured or decided it."""


class SettingWrong(Exception):
    """The setting doesn't exist, or its value makes no sense."""


class Settings:
    def __init__(self, values):
        self._values = values

    def _find(self, name):
        place = self._values
        for part in name.split('.'):
            if not isinstance(place, dict) or part not in place:
                raise SettingWrong('There is no setting called %s. Check the spelling.' % name)
            place = place[part]
        return place

    def is_unknown(self, name):
        value = self._find(name)
        return isinstance(value, str) and value.startswith('unknown')

    def get(self, name):
        value = self._find(name)
        if isinstance(value, dict):
            raise SettingWrong('%s is a group. Ask for one setting inside it: %s'
                               % (name, ', '.join(value)))
        if self.is_unknown(name):
            raise SettingUnknown('STOPPED: %s is not known yet (%s). Put the value in '
                                 'shared/settings.toml.' % (name, value))
        return value

    def names(self, group):
        """The names inside a group, such as every gust type."""
        value = self._find(group)
        if not isinstance(value, dict):
            raise SettingWrong('%s is one setting, not a group' % group)
        return list(value)

    def group(self, name):
        """A copy of a whole group. Only for listing or saving, not for using a value."""
        self.names(name)
        return copy.deepcopy(self._find(name))

    def changed(self, changes):
        """A copy with some settings changed. The original stays the same."""
        new = Settings(copy.deepcopy(self._values))
        for name, value in changes.items():
            if isinstance(new._find(name), dict):
                raise SettingWrong('%s is a group, not one setting' % name)
            group, _, last = name.rpartition('.')
            new._find(group)[last] = value
        return new

    def save_copy(self, file):
        """Write down exactly which settings a run used."""
        with open(file, 'w') as f:
            json.dump(self._values, f, indent=1)


def load(file=SETTINGS_FILE):
    with open(file, 'rb') as f:
        return Settings(tomllib.load(f))


def controller_and_warning(settings):
    """What the test label means, such as T5 -> ('learning', 'scout')."""
    test = 'tests.' + settings.get('run.test')
    return settings.get(test + '.controller'), settings.get(test + '.warning')


def check_src_allows(settings):
    """Stop a real flight, or real results, that use a change to Addendum 1 the fair's safety
    committee (the SRC) hasn't said yes to. Pretend flights may use all of them."""
    used = {'across': settings.get('run.path') == 'across',
            'push': settings.get('analysis.deviation') == 'push',
            'front_speed': settings.get('warning.front_speed_share') != 1}
    allowed = settings.get('src.allowed_changes')
    waiting = [name for name, here in used.items() if here and name not in allowed]
    if waiting:
        raise SettingWrong('This uses a change to Addendum 1 that the SRC has not allowed yet: %s. '
                           'Once it says yes, a person adds the name to src.allowed_changes.'
                           % ', '.join(waiting))


def check_run(settings):
    """Stop before a run starts if the [run] choices don't fit together."""
    def must_be_one_of(name, allowed):
        value = settings.get(name)
        if value not in allowed:
            raise SettingWrong('%s is %r. It has to be one of: %s'
                               % (name, value, ', '.join(str(a) for a in allowed)))

    must_be_one_of('run.test', settings.names('tests'))
    must_be_one_of('run.gust_type', settings.names('gusts'))
    must_be_one_of('run.path', PATHS)
    must_be_one_of('run.spacing', ['main', 'near'])
    must_be_one_of('run.warning_route', ['computer', 'drone_to_drone'])
    must_be_one_of('run.fan_pattern', settings.get('fans.patterns'))
    must_be_one_of('run.added_delay_ms', settings.get('warning.allowed_added_delays_ms'))
    must_be_one_of('run.scout_drone', settings.names('drones'))
    must_be_one_of('run.follower_drone', settings.names('drones'))
    if settings.get('run.scout_drone') == settings.get('run.follower_drone'):
        raise SettingWrong('The scout and the follower are set to the same drone.')
    if not 0 < settings.get('warning.front_speed_share') <= 2:
        raise SettingWrong('warning.front_speed_share has to be above 0 and at most 2.')
    if not 0 < settings.get('run.fan_percent') <= 100:
        raise SettingWrong('run.fan_percent has to be above 0 and at most 100.')
    # Better to stop here than when the gust is already on its way to a flying drone.
    warning = controller_and_warning(settings)[1]
    needed = ['run.scout_battery_id', 'run.follower_battery_id']
    if warning == 'scout':
        needed += ['warning.detect_above_m_s', 'warning.watch_before_sending_ms']
    elif warning == 'reference':
        gust = 'gusts.%s.' % settings.get('run.gust_type')
        needed += [gust + 'travel_time_%s_ms' % settings.get('run.spacing'),
                   gust + 'reference_strength_m_s']
    route = settings.get('run.warning_route')
    if (warning, route) in (('reference', 'computer'), ('scout', 'drone_to_drone')):
        needed.append('warning.radio_hop_ms')
    for name in needed:
        settings.get(name)
    if warning == 'none' and settings.get('run.added_delay_ms') != 0:
        raise SettingWrong('%s has no warning, so run.added_delay_ms has to be 0.'
                           % settings.get('run.test'))
