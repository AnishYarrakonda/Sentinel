"""Runs the drone app's wind estimate task on this computer. Simulation only.

What the app sends is tested in test_warning_routes.py, the landing in test_landing.py and
the wind math in test_estimator.py.
"""

import os
import random
import re
import shutil
import subprocess
import tempfile
import unittest

from estimator.export_c import to_c
from estimator.wind import INPUTS, WindEstimator
from sim.run_gust import sim_settings
from tests.test_estimator import pretend_fitted, pretend_reading

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'warning', 'drone_app')
SOURCE = os.path.join(APP, 'src')
SOURCES = {'none': 0, 'physics': 1, 'network': 2}

STUBS = {
    'autoconf.h': '',                      # the real app-config goes in here
    'app.h': '#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n',
    'usec_time.h': '#include <stdint.h>\nuint64_t usecTimestamp(void);\n',
    'FreeRTOS.h': '''#pragma once
#include <stdint.h>
typedef uint32_t TickType_t; typedef uint32_t StackType_t; typedef int StaticTask_t;
#define M2T(x) (x)
''',
    'task.h': '''TickType_t xTaskGetTickCount(void);
void vTaskDelay(TickType_t ticks);
void vTaskDelete(void *task);
void *xTaskCreateStatic(void (*code)(void *), const char *name, uint32_t words, void *given,
                        int priority, StackType_t *stack, StaticTask_t *task);
''',
    'log.h': '''typedef uint16_t logVarId_t;
logVarId_t logGetVarId(const char *group, const char *name);
float logGetFloat(logVarId_t id);
#define logVarIdIsValid(id) ((id) != 0xffffu)
#define LOG_GROUP_START(name)
#define LOG_ADD(type, name, address) const void *logged_##name = address;
#define LOG_GROUP_STOP(name)
''',
    # Each line of input is how late the task gets its turn (ms), then what the sensors say.
    'main.c': r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "FreeRTOS.h"
#include "log.h"
#include "task.h"
#include "wind_app.h"
extern const void *logged_speed, *logged_source, *logged_trusted;
static uint32_t now; static float sensors[15]; static int names, readings;
static const char *missing = ""; static void (*code)(void *);
uint32_t xTaskGetTickCount(void) { return now; }
uint64_t usecTimestamp(void) { return 1000ull * now; }
logVarId_t logGetVarId(const char *group, const char *name) {
  char both[40]; snprintf(both, sizeof(both), "%s.%s", group, name);
  if (!strcmp(both, missing)) return 0xffff;
  fprintf(stderr, "%s ", both); return names++; }
float logGetFloat(logVarId_t id) { if (id > 14) abort(); return sensors[id]; }
void vTaskDelete(void *task) { (void)task; printf("gave up\n"); exit(0); }
void *xTaskCreateStatic(void (*c)(void *), const char *n, uint32_t words, void *given,
                        int priority, StackType_t *stack, StaticTask_t *task) {
  (void)n; (void)words; (void)given; (void)stack;
  printf("priority %d\n", priority); code = c; return task; }
void vTaskDelay(uint32_t ticks) {
  if (ticks == 0 || ticks > 10) abort();
  if (readings++) printf("%u %.9g %d %d\n", now, *(const float *)logged_speed,
                         *(const uint8_t *)logged_source, *(const uint8_t *)logged_trusted);
  unsigned late;
  if (scanf("%u", &late) != 1) exit(0);
  for (int i = 0; i < 15; i++) if (scanf("%f", &sensors[i]) != 1) abort();
  now += ticks + late; }
int main(int count, char **words) {
  if (count > 1) missing = words[1];
  windStart(); printf("started\n"); code(NULL); return 1; }
'''}


def app_config():
    with open(os.path.join(APP, 'app-config')) as f:
        return dict(line.strip().split('=') for line in f if '=' in line)


@unittest.skipUnless(shutil.which('gcc'), 'needs a C compiler')
class WindTaskTests(unittest.TestCase):
    def build(self, kind):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings, fitted = sim_settings({'estimator.kind': kind}), pretend_fitted(3)
        config = '#define CONFIG_APP_PRIORITY %s\n' % app_config()['CONFIG_APP_PRIORITY']
        for name, text in (STUBS | {'autoconf.h': config,
                                    'wind_numbers.h': to_c(settings, fitted)}).items():
            with open(os.path.join(folder.name, name), 'w') as f:
                f.write(text)
        program = os.path.join(folder.name, 'wind')
        subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I', folder.name,
                        '-I', SOURCE, os.path.join(SOURCE, 'wind_app.c'),
                        os.path.join(SOURCE, 'wind_math.c'), os.path.join(folder.name, 'main.c'),
                        '-lm', '-o', program], check=True)
        return program, WindEstimator(settings, fitted)

    def run_c(self, program, lines=(), missing=()):
        done = subprocess.run([program, *missing], input='\n'.join(lines), capture_output=True,
                              text=True, check=True)
        return done.stdout.splitlines(), done.stderr.split()

    def test_same_answers_as_python_even_when_it_runs_late(self):
        for kind in ('physics', 'network'):
            with self.subTest(kind):
                program, python = self.build(kind)
                dice, lines, want, now, late = random.Random(5), [], [], 0, 0
                for i in range(300):
                    row = pretend_reading(dice.uniform(0, 3.3), dice)
                    late = dice.choice([5, 9, 30, 200]) if i % 37 == 30 else dice.choice([0, 0, 1])
                    now += 10 + late
                    drone = row | {'pitch_deg': -row['pitch_deg']}    # the drone's sign
                    lines.append(' '.join(['%d' % late] + ['%.9g' % drone[n] for n in INPUTS]))
                    want.append((now, python.update(row, now)))
                out, _ = self.run_c(program, lines)
                got = [line.split() for line in out[2:]]
                self.assertEqual(len(got), len(want))
                for (when, speed, source, trusted), (now, answer) in zip(got, want):
                    self.assertEqual((int(when), int(source), bool(int(trusted))),
                                     (now, SOURCES[answer.source], answer.trusted))
                    if answer.wind_m_s is not None:
                        self.assertAlmostEqual(float(speed), answer.wind_m_s, delta=2e-3)
                sources = [answer.source for _, answer in want]
                self.assertIn(kind, sources)
                self.assertGreater(sources[20:].count('none'), 10)     # it did start over

    def test_starts_below_the_landing_and_reads_the_right_sensors(self):
        program, _ = self.build('physics')
        out, names = self.run_c(program)
        self.assertEqual(out, ['priority 0', 'started'])
        self.assertGreater(int(app_config()['CONFIG_APP_PRIORITY']), 0)
        self.assertEqual(names, ['stateEstimate.roll', 'stateEstimate.pitch', 'stateEstimate.yaw',
                                 'gyro.x', 'gyro.y', 'gyro.z', 'acc.x', 'acc.y', 'acc.z',
                                 'motor.m1', 'motor.m2', 'motor.m3', 'motor.m4',
                                 'stateEstimate.vx', 'stateEstimate.vy'])

    def test_a_missing_sensor_only_ends_the_estimate(self):
        # On the drone, reading a name that isn't there would stop everything.
        program, _ = self.build('physics')
        out, _ = self.run_c(program, missing=['acc.x'])
        self.assertEqual(out[-1], 'gave up')

    def test_the_landing_and_the_wind_share_nothing(self):
        def code(name):
            with open(os.path.join(SOURCE, name)) as f:
                return re.sub(r'(?s)/\*.*?\*/|//[^\n]*', '', f.read())
        self.assertNotIn('wind', code('landing.c').lower())
        for name in ('wind_app.c', 'wind_math.c'):
            # nothing the landing could end up waiting for
            self.assertNotRegex(code(name), r'(?i)landing\.h|semaphore|mutex|queue|critical|suspend')
        loop = code('warning_app.c').split('void appMain(void)')[1].split('while (1)')[1]
        self.assertNotIn('wind', loop.lower())


if __name__ == '__main__':
    unittest.main()
