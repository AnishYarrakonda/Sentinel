"""One real drone, reached through the Crazyradio. The only file here that uses cflib.

flight/pretend.py has a stand-in with the same functions, so everything else
can be tested without a radio.

Every command goes through send() from drones/fly_both.py. It skips a drone
whose last message is still stuck, so one lost radio can't block the other drone.
"""

import struct
import time
from collections import deque

from cflib.crazyflie.log import LogConfig
from cflib.crtp import radiodriver
from cflib.crtp.crtpstack import CRTPPacket, CRTPPort
import cflib.crtp

from drones.fly_both import connect_once, disconnect, send

RETRIES_BEFORE_GIVING_UP = 500   # same as fly_both.py: ride out short radio blips
STALE_MS = 15                    # the three groups of readings belong together within this
ECHO = struct.Struct('<Bd')      # our mark, then the time we sent it
ECHO_MARK = 1                    # cflib uses 0 for its own

# A drone can send at most 26 bytes in one message, so its readings come in three.
# Position and tilt stay full size numbers, because only those can say "broken" (NaN).
GROUPS = {
    'where': [('stateEstimate.x', 'float'), ('stateEstimate.y', 'float'),
              ('stateEstimate.z', 'float'), ('stateEstimate.roll', 'float'),
              ('stateEstimate.pitch', 'float'), ('supervisor.info', 'uint16_t'),
              ('pm.vbatMV', 'uint16_t')],
    'motion': [('stateEstimateZ.vx', 'int16_t'), ('stateEstimateZ.vy', 'int16_t'),
               ('stateEstimateZ.vz', 'int16_t'), ('stateEstimate.yaw', 'FP16'),
               ('controller.roll', 'FP16'), ('controller.pitch', 'FP16'),
               ('gyro.x', 'FP16'), ('gyro.y', 'FP16'), ('gyro.z', 'FP16'),
               ('acc.x', 'FP16'), ('acc.y', 'FP16'), ('acc.z', 'FP16')],
    'motors': [('motor.m1', 'uint16_t'), ('motor.m2', 'uint16_t'), ('motor.m3', 'uint16_t'),
               ('motor.m4', 'uint16_t'),
               ('lighthouse.rawAngle0xlh2', 'float'), ('lighthouse.rawAngle1xlh2', 'float')],
}


def start_radio():
    cflib.crtp.init_drivers()
    radiodriver.set_retries_before_disconnect(RETRIES_BEFORE_GIVING_UP)


def address_for(settings, name):
    """The drone's radio address. Drone to drone needs quiet moments on the radio."""
    address = settings.get('drones.' + name)
    if settings.get('run.warning_route') == 'drone_to_drone':
        address += '?rate_limit=%d' % settings.get('radio.drone_to_drone_rate_limit')
    return address


def make_reading(stamp_ms, where, motion, motors):
    """Put the three groups together, with the names used in samples.csv."""
    # The drone's own pitch has the opposite sign to our logs. In our logs
    # + pitch pushes the drone toward +x (see sim/pretend_drones.py).
    return {
        'sender_time_us': stamp_ms * 1000,
        'x_m': where['stateEstimate.x'], 'y_m': where['stateEstimate.y'],
        'z_m': where['stateEstimate.z'],
        'vx_m_s': motion['stateEstimateZ.vx'] / 1000, 'vy_m_s': motion['stateEstimateZ.vy'] / 1000,
        'vz_m_s': motion['stateEstimateZ.vz'] / 1000,
        'roll_deg': where['stateEstimate.roll'], 'pitch_deg': -where['stateEstimate.pitch'],
        'yaw_deg': motion['stateEstimate.yaw'],
        'command_roll_deg': motion['controller.roll'],
        'command_pitch_deg': -motion['controller.pitch'],
        'gyro_x_deg_s': motion['gyro.x'], 'gyro_y_deg_s': motion['gyro.y'],
        'gyro_z_deg_s': motion['gyro.z'],
        'acc_x_g': motion['acc.x'], 'acc_y_g': motion['acc.y'], 'acc_z_g': motion['acc.z'],
        'motor1': motors['motor.m1'], 'motor2': motors['motor.m2'],
        'motor3': motors['motor.m3'], 'motor4': motors['motor.m4'],
        'battery_v': where['pm.vbatMV'] / 1000,
        'flags': where['supervisor.info'],
        'angles': (motors['lighthouse.rawAngle0xlh2'], motors['lighthouse.rawAngle1xlh2']),
    }


class RadioDrone:
    def __init__(self, name, address, now_us):
        self.name, self.address, self.now_us = name, address, now_us
        self.scf = None
        self.readings = deque()      # (when it arrived, reading)
        self.packets = deque()       # (when it arrived, bytes) from the drone's warning app
        self.echoes = deque()        # round trip times, in us
        self._groups = {}

    # ---------- connecting ----------

    def connect(self, rate_hz, tries=3):
        """Returns False if the drone doesn't answer."""
        for _ in range(tries):
            self.scf = connect_once(self.address)
            if self.scf:
                break
            time.sleep(1)
        else:
            return False
        cf = self.scf.cf
        cf.appchannel.packet_received.add_callback(
            lambda data: self.packets.append((self.now_us(), bytes(data))))
        cf.add_header_callback(self._echo_came_back, CRTPPort.LINKCTRL, 0)
        for name, variables in GROUPS.items():
            log = LogConfig(name=name, period_in_ms=1000 // rate_hz)
            for variable, kind in variables:
                log.add_variable(variable, kind)
            cf.log.add_config(log)
            log.data_received_cb.add_callback(
                lambda stamp, data, _, name=name: self._group_came(name, stamp, data))
            log.start()
        return True

    def close(self):
        if self.scf:
            disconnect(self.scf)

    def read_setting(self, name):
        """One of the drone's own settings, such as 'posCtlPid.xKp'."""
        return float(self.scf.cf.param.get_value(name))

    def facts(self):
        """What the drone says about itself. Missing values come back as None."""
        def number(which):
            try:
                return self.read_setting(which)
            except Exception:      # it dropped off, or this firmware doesn't have it
                return None
        return {'lighthouse_deck': number('deck.bcLighthouse4') == 1,
                'controller': number('stabilizer.controller'),
                'estimator': number('stabilizer.estimator'),
                'position_kp': number('posCtlPid.xKp')}

    # ---------- listening. These run on cflib's own thread. ----------

    def _group_came(self, name, stamp, data):
        self._groups[name] = (stamp, data)
        if len(self._groups) < len(GROUPS) or name != 'where':
            return
        stamps = [when for when, _ in self._groups.values()]
        if max(stamps) - min(stamps) > STALE_MS:
            return                  # part of it is missing, so don't mix old and new
        self.readings.append((self.now_us(), make_reading(
            stamp, *(self._groups[group][1] for group in GROUPS))))

    def _echo_came_back(self, packet):
        if len(packet.data) == ECHO.size:
            mark, sent = ECHO.unpack(packet.data)
            if mark == ECHO_MARK:
                self.echoes.append(self.now_us() - sent)

    def is_open(self):
        return bool(self.scf and self.scf.is_link_open())

    # ---------- talking. Every one of these returns False if it couldn't be sent. ----------

    def fly_to(self, spot):
        return send(self.scf, self.scf.cf.commander.send_position_setpoint, *spot, 0.0)

    def come_down_level(self, height):
        """Stay level at this height, without using the sideways position."""
        return send(self.scf, self.scf.cf.commander.send_zdistance_setpoint, 0.0, 0.0, 0.0, height)

    def stop_motors(self):
        return send(self.scf, self.scf.cf.commander.send_stop_setpoint)

    def cut(self):
        """Emergency stop. The motors stay locked until the drone is turned off and on."""
        return send(self.scf, self.scf.cf.supervisor.send_emergency_stop)

    def still_here(self):
        """After the first one of these, the drone cuts its own motors if it hears none for 1 s."""
        return send(self.scf, self.scf.cf.supervisor.send_emergency_stop_watchdog)

    def send_packet(self, data):
        """To the warning app on the drone."""
        return send(self.scf, self.scf.cf.appchannel.send_packet, data)

    def ping(self):
        packet = CRTPPacket()
        packet.set_header(CRTPPort.LINKCTRL, 0)
        packet.data = ECHO.pack(ECHO_MARK, self.now_us())
        return send(self.scf, self.scf.cf.send_packet, packet)
