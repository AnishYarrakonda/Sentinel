"""Turns the wind sensor's raw numbers into wind speed, and logs them.

The Arduino reads the sensor, so its times are on the same clock as the flaps.
It sends two raw numbers from 0 to 1023: the wind voltage and the temperature
voltage. This file does the rest.

A reading we can't trust gets an EMPTY wind speed and a reason. Never 0,
because 0 would mean calm air.

Another sensor? Write a class with a speed() like RevP's and add it to SENSORS.
"""

from shared.coordinates import flap_distance_from_x, scout_spot, x_from_flap_distance

MPH_IN_M_S = 0.44704
NOT_CONNECTED = -1


class RevP:
    """Modern Device Wind Sensor Rev P. It heats itself and measures how fast wind cools it.

    Both formulas are the maker's, for an average sensor near 25 C:
    https://moderndevice.com/blogs/documentation/calibrating-the-rev-p-wind-sensor-from-a-new-regression
    Only the still-air voltage is measured on our own sensor.
    """

    def __init__(self, settings):
        get = lambda name: settings.get('wind_sensor.' + name)
        self.volts_per_count = get('board_5v_v') / 1023
        self.zero_v, self.max_v = get('zero_wind_v'), get('max_out_v')
        self.below_zero_ok_v = get('below_zero_ok_v')
        self.coldest_c, self.hottest_c = get('temperature_ok_c')

    def speed(self, out_count, temperature_count):
        """(wind in m/s, None), or (None, what is wrong)."""
        if NOT_CONNECTED in (out_count, temperature_count):
            return None, 'not connected'
        volts, celsius = self.volts(out_count), self.celsius(temperature_count)
        if not self.coldest_c <= celsius <= self.hottest_c:
            return None, 'temperature out of range'
        if volts > self.max_v:
            return None, 'voltage too high'
        if volts < self.zero_v - self.below_zero_ok_v:
            return None, 'voltage below still air'     # no power, or still heating up
        above = max(0.0, volts - self.zero_v)
        mph = (above / (3.038517 * celsius ** 0.115157) / 0.087288) ** 3.009364
        return mph * MPH_IN_M_S, None

    def volts(self, count):
        return count * self.volts_per_count

    def celsius(self, count):
        return (self.volts(count) - 0.400) / 0.0195


SENSORS = {'rev_p': RevP}


def make_sensor(settings):
    """The sensor named in the settings, or None. Stops if its calibration is unknown."""
    kind = settings.get('wind_sensor.kind')
    if kind == 'none':
        return None
    if kind not in SENSORS:
        raise ValueError('wind_sensor.kind has to be none or one of: ' + ', '.join(SENSORS))
    return SENSORS[kind](settings)


def sensor_spot(settings):
    """Where the sensor stands, as (x, y, z) in meters."""
    spot = settings.get('wind_sensor.spot')
    if spot == 'beside_scout':
        x, y, z = scout_spot(settings)
        return x, y + settings.get('wind.sensor_beside_scout_m'), z
    from_flaps, y, height = spot
    return x_from_flap_distance(settings, from_flaps), y, height


def flat_since(settings, readings, problems):
    """Where the sensor stopped changing: the first reading of the flat stretch at the end.
    None if it changed until the end. Readings with a problem don't say anything here."""
    good = [i for i, problem in enumerate(problems) if problem is None]
    within = settings.get('wind_sensor.stuck_within_counts')
    low, high, since, length = float('inf'), -float('inf'), None, 0
    for i in reversed(good):
        low, high = min(low, readings[i][1]), max(high, readings[i][1])
        if high - low > within:
            break
        since, length = i, length + 1
    enough = settings.get('wind_sensor.stuck_after_s') * settings.get(
        'wind_sensor.readings_per_s')
    return since if length >= enough else None


def gust_reaches(settings, speeds, spot):
    """Does this gust blow on the sensor? Yes if it stands in front of the wall, at the height
    of a fan row that runs. speeds is how fast each fan runs, such as {'R1C1': 60, ...}."""
    x, y, z = spot
    size, rows = settings.get('fans.fan_size_m'), settings.get('fans.rows')
    running = {int(fan[1:].split('C')[0]) for fan, percent in speeds.items() if percent}
    return (flap_distance_from_x(settings, x) > 0
            and abs(y) <= settings.get('fans.grid_width_m') / 2
            and any(abs(z - settings.get('fans.center_height_m')
                        - ((rows + 1) / 2 - row) * size) <= size for row in running))


class WindLog:
    """Keeps the readings of one gust and writes them down when it is over.

    The readings go to the log and nowhere else. The sensor feels every gust, so
    the flight side must never see them.
    """

    def __init__(self, settings, clock, log):
        self.settings, self.clock, self.log = settings, clock, log
        self.sensor, self.spot = make_sensor(settings), sensor_spot(settings)
        self.gust_number, self.readings = None, []

    def start(self, gust_number):
        self.gust_number, self.readings = gust_number, []

    def heard(self, device_us, out_count, temperature_count, arrival_us):
        if self.gust_number is not None:
            self.readings.append((device_us, out_count, temperature_count, arrival_us))

    def finish(self, flaps_told_us, gust_came):
        """Write this gust's readings. gust_came is False if no gust could reach the sensor.
        Returns what is wrong with the second before the flaps were told to open (shared
        time), or None if the wind is known there."""
        number, readings = self.gust_number, self.readings
        self.gust_number, self.readings = None, []
        if number is None or not self.clock.checks:
            return 'no readings'
        times = [self.clock.to_shared_us(reading[0]) for reading in readings]
        problems = self.problems(readings)
        self.mark_stuck(readings, times, problems, flaps_told_us, gust_came)
        self.write(number, self.spot, readings, problems)
        if flaps_told_us is None:
            return None
        before_us = self.settings.get('analysis.before_gust_s') * 1e6
        early = [problem for time, problem in zip(times, problems)
                 if -before_us <= time - flaps_told_us < 0]
        bad = [problem for problem in early if problem]
        wanted = before_us / 1e6 * self.settings.get('wind_sensor.readings_per_s')
        if len(early) < wanted / 2:
            return 'only %d of %d readings' % (len(early), wanted)
        # The analysis averages the good ones, so a few bad ones are fine. Half isn't.
        return max(set(bad), key=bad.count) if len(bad) > len(early) / 2 else None

    def problems(self, readings):
        return [self.sensor.speed(out, temperature)[1] for _, out, temperature, _ in readings]

    def mark_stuck(self, readings, times, problems, flaps_told_us, gust_came):
        """Calm air can give the same number for a long time, just like a stuck sensor. The
        gust tells them apart: only a stuck sensor doesn't notice it."""
        since = flat_since(self.settings, readings, problems)
        if since is None:
            return
        why = "can't tell if stuck"
        if flaps_told_us is not None:
            if times[since] >= flaps_told_us:
                return                  # it changed after the flaps opened, so it works
            felt = sum(time >= flaps_told_us and problem is None
                       for time, problem in zip(times, problems))
            window = (self.settings.get('analysis.window_s')
                      * self.settings.get('wind_sensor.readings_per_s'))
            if gust_came and felt > window / 2:
                why = 'stuck'
        for i in range(since, len(problems)):
            problems[i] = problems[i] or why

    def write(self, gust_number, spot, readings, problems):
        """Write readings to both files. One with a problem gets no wind speed."""
        x, y, z = spot
        for (device_us, out, temperature, arrival), problem in zip(readings, problems):
            self.log.write('wind', {
                'gust_number': gust_number, 'sensor_time_us': device_us,
                'sensor_time_shared_us': self.clock.to_shared_us(device_us),
                'arrival_time_shared_us': arrival, 'x_m': x, 'y_m': y, 'z_m': z,
                'wind_m_s': None if problem else self.sensor.speed(out, temperature)[0]})
            self.log.write('wind_raw', {
                'gust_number': gust_number, 'sensor_time_us': device_us, 'out_count': out,
                'temperature_count': temperature, 'problem': problem})
