"""SENTINEL fan_pico, version 1. Runs on each of the 3 Raspberry Pi Picos.

It sets the speed of each fan on its own. The computer sends one short line at
a time over USB:

    f R1C1 40    set one fan to 40 percent   ->  OK,FAN,R1C1,40
    s            status                      ->  STATUS,<board number>,<fans that are on>
    k            keep going, I'm still here  ->  (no reply)
    x            stop: all its fans to 0     ->  OK,STOP
    (nothing heard for 1 second)             ->  all fans to 0, then FAULT,QUIET

R1 is the top row and C1 the first column. All 3 Picos run this same file. A
small file on each one, board_number.txt, holds just 1, 2 or 3 and says which
Pico it is. Without it, the board refuses to turn any fan on.

The settings below are copies of [picos] in shared/settings.toml, because a
Pico can't read that file. A test checks that they match.
"""

import select
import sys
import time

COLUMNS = {1: (1, 2), 2: (3, 4, 5), 3: (6, 7)}   # board number -> its fan columns
ROWS = 5
FIRST_PIN = 0            # a board's first fan is on GP0, the next on GP1, and so on
PWM_HZ = 25000           # PC fans listen for 25,000 pulses a second
STOP_IF_QUIET_MS = 1000
FROZEN_MS = 2000         # if this program freezes for this long, the Pico restarts
INVERTED = False         # True only if the level shifters turn high into low
FULL = 65535             # what the Pico calls 100 percent


def fans_of(board):
    """The fan names of one board, in pin order: R1C1, R2C1, ..."""
    return ['R%dC%d' % (row, column) for column in COLUMNS.get(board, ())
            for row in range(1, ROWS + 1)]


def pins_used():
    """Enough pins for the biggest board. None of these share a speed signal."""
    return range(FIRST_PIN, FIRST_PIN + max(len(c) for c in COLUMNS.values()) * ROWS)


def duty(percent):
    share = percent * FULL // 100
    return FULL - share if INVERTED else share


class FanBoard:
    """The rules. It gets the hardware handed to it, so a test can pretend."""

    def __init__(self, board, set_duty, say):
        self.fans = fans_of(board)
        self.board, self.set_duty, self.say = board, set_duty, say
        self.percent = [0] * len(self.fans)
        self.heard_ms = 0

    def any_on(self):
        return any(self.percent)

    def stop(self):
        for number in range(len(self.fans)):
            self.set_duty(number, duty(0))
            self.percent[number] = 0

    def check(self, now_ms):
        """Runs over and over. Stops the fans if the computer went quiet."""
        if self.any_on() and time.ticks_diff(now_ms, self.heard_ms) > STOP_IF_QUIET_MS:
            self.stop()          # stop first, talk after
            self.say('FAULT,QUIET')

    def line(self, text, now_ms):
        self.heard_ms = now_ms
        words = text.upper().split()
        if not words:
            return
        command = words[0]
        if command == 'X':       # always stop, even if extra text was typed
            self.stop()
            self.say('OK,STOP')
        elif command == 'K' and len(words) == 1:
            pass
        elif command == 'S' and len(words) == 1:
            on = sum(1 for percent in self.percent if percent)
            self.say('STATUS,%d,%d' % (self.board, on))
        elif command == 'F' and len(words) == 3:
            self.set_fan(words[1], words[2])
        else:
            self.say('ERR,UNKNOWN_COMMAND')

    def set_fan(self, name, percent):
        if not self.fans:
            self.say('ERR,NO_BOARD_NUMBER')
        elif name not in self.fans or not percent.isdigit() or int(percent) > 100:
            self.say('ERR,RANGE')
        else:
            number = self.fans.index(name)
            self.percent[number] = int(percent)
            self.set_duty(number, duty(int(percent)))
            self.say('OK,FAN,%s,%d' % (name, int(percent)))


def read_board_number():
    try:
        with open('board_number.txt') as f:
            number = int(f.read())
        return number if number in COLUMNS else 0
    except (OSError, ValueError):
        return 0


def main():
    import machine

    # First of all: every speed wire to 0, before anything else can go wrong.
    pwms = [machine.PWM(machine.Pin(pin), freq=PWM_HZ, duty_u16=duty(0)) for pin in pins_used()]
    board = FanBoard(read_board_number(), lambda number, value: pwms[number].duty_u16(value), print)
    print('INFO,SENTINEL fan_pico v1 board %d ready' % board.board)

    keyboard = select.poll()
    keyboard.register(sys.stdin, select.POLLIN)
    text, watchdog = '', None
    try:
        while True:
            while keyboard.poll(0):
                letter = sys.stdin.read(1)
                if letter in '\r\n':
                    board.line(text, time.ticks_ms())
                    text = ''
                elif len(text) < 40:
                    text += letter
            board.check(time.ticks_ms())
            # The watchdog restarts a frozen Pico. It can't be switched off again, so it
            # only starts with the first fan. Until then you can still edit this file.
            if watchdog is None and board.any_on():
                watchdog = machine.WDT(timeout=FROZEN_MS)
            if watchdog:
                watchdog.feed()
            time.sleep_ms(1)
    finally:
        board.stop()             # also on an error, or when someone stops the program


if __name__ == '__main__':
    main()
