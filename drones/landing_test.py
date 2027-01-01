# SENTINEL landing test: does a drone that loses its radio really land by itself?
# Written with AI help (Claude, Dec 31, 2026). Practice only, not experiment data.
#
# One drone hovers low. Then it stops hearing us, and our app on the drone
# (warning/drone_app/src/landing.c) has to land it. It uses the checks and safety
# rules in fly_both.py, and never takes off until you type go. The steps for people
# are in docs/lost-radio-test.md. Read those first.
#
#   python landing_test.py 1          Drone 1. The program goes quiet, radio still on.
#                                     ENTER or Ctrl+C twice still cuts the motors.
#   python landing_test.py 1 unplug   Drone 1. You pull out the Crazyradio.
#                                     After that NOTHING can stop the drone.
#   python landing_test.py 2          The same for Drone 2.

import os
import sys
import time

import cflib.crtp
from cflib.crtp import radiodriver

import fly_both
from fly_both import packets

HEIGHT = 0.4             # low, in meters
HOVER_TIME = 3           # seconds of hovering before it goes quiet
UNPLUG_TIME = 20         # seconds you get to pull out the radio. Then it lands normally
FOLDER = os.path.dirname(os.path.abspath(__file__))


def fly_once(number, unplug):
    name = 'Drone %s' % number
    fly_both.DRONES = {name: fly_both.DRONES[name]}
    fly_both.HEIGHT = HEIGHT
    fly_both.HOVER_TIME = UNPLUG_TIME if unplug else HOVER_TIME
    fly_both.GO_QUIET = not unplug
    fly_both.FLIGHT_FILE = os.path.join(FOLDER, 'landing_test_readings.csv')
    fly_both.LOG_FILE = os.path.join(FOLDER, 'landing_test_log.txt')
    say = fly_both.say
    say('===== %s, landing test, %s, %s =====' % (
        time.strftime('%b %d %Y, %H:%M'), name, 'radio pulled out' if unplug else 'program quiet'))
    say('Only %s flies. Some messages below still say "both".' % name)
    cflib.crtp.init_drivers()
    radiodriver.set_retries_before_disconnect(500)
    drones, infos = {}, {}
    try:
        fly_both.get_ready(drones, infos, 1)
        if unplug:
            say('Once it hovers, you have %d seconds to pull out the Crazyradio. After that, '
                'nothing can stop the drone, not even ENTER.' % UNPLUG_TIME)
        if not fly_both.ask_to_fly(drones, infos):
            say('Okay, stopping here.')
            return
        say('Hold on 3 seconds...')
        fly_both.zero_position(drones, infos)
        finished = fly_both.fly(drones, infos)
        info = infos[name]
        if unplug:
            say('We could not hear it, so write down what you SAW: did it come down slowly, '
                'and did the motors stop on the floor?' if info['alone'] else
                'NOT TESTED: the radio was never lost.')
        elif finished and info['app_doing'] in (packets.STOPPED, packets.LOCKED):
            say('The app says it landed %s by itself. Write down what you saw too.' % name)
        else:
            say('NOT PASSED. Write down what you saw, and keep both log files.')
    except fly_both.Problem as why:
        say('STOPPED, NOTHING WILL FLY: %s' % why)
    finally:
        fly_both.disconnect_all(drones)


def main():
    asked = sys.argv[1:]
    if asked and asked[0] in ('1', '2') and asked[1:] in ([], ['unplug']):
        fly_once(asked[0], unplug=len(asked) == 2)
    else:
        print('Read docs/lost-radio-test.md first. Then add the drone, like: 1\n'
              'For the second part, with the radio pulled out: 1 unplug')


if __name__ == '__main__':
    main()
