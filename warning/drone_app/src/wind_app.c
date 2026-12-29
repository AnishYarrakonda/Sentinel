/* Runs the wind estimate, 100 times a second, in a task of its own.
 *
 * It only reads sensors and shares its answer as log values. It never sends a
 * command to the motors or changes how the drone flies. Sending the warning is
 * warning_app.c's job.
 *
 * It must never hold up the gentle landing in landing.c. So its task has the lowest
 * priority there is: whenever the landing has something to do, the chip drops this and
 * does that first. The drone's idle task has this priority too and takes turns with it.
 * The idle task feeds the watchdog (which restarts the drone if nobody feeds it for
 * a moment), so even an estimate that got stuck couldn't make the drone restart.
 *
 * NOT TESTED ON A DRONE. It builds with the maker's firmware, and it is tested on a
 * computer.
 */
#include "autoconf.h"
#include "FreeRTOS.h"
#include "task.h"

#include "app.h"
#include "log.h"
#include "usec_time.h"

#include "wind_app.h"
#include "wind_math.h"
#include "wind_numbers.h"

#define PRIORITY 0
#define STACK_WORDS 350
#define EVERY_MS 10
#define TOO_LATE_MS 15       /* a reading was missed. The same limit as estimator/wind.py */

_Static_assert(PRIORITY < CONFIG_APP_PRIORITY, "the landing has to come first");

/* In the main memory. The drone's small fast memory (CCM) is almost full. */
static StackType_t stack[STACK_WORDS];
static StaticTask_t task;

static float windNow = 0.0f;
static uint8_t windFrom = WIND_NONE;
static uint8_t windTrusted = 0;
static uint32_t tookUs = 0;                      /* how long the last one took, with interruptions */
static uint32_t version = WIND_FINGERPRINT;      /* which fitted file this is */

/* The same order as INPUTS in estimator/wind.py. */
static const char *const NAMES[WIND_INPUTS][2] = {
  {"stateEstimate", "roll"}, {"stateEstimate", "pitch"}, {"stateEstimate", "yaw"},
  {"gyro", "x"}, {"gyro", "y"}, {"gyro", "z"},
  {"acc", "x"}, {"acc", "y"}, {"acc", "z"},
  {"motor", "m1"}, {"motor", "m2"}, {"motor", "m3"}, {"motor", "m4"},
  {"stateEstimate", "vx"}, {"stateEstimate", "vy"},
};

static void windTask(void *unused) {
  (void)unused;
  static logVarId_t ids[WIND_INPUTS];
  static float reading[WIND_INPUTS];
  for (int i = 0; i < WIND_INPUTS; i++) {
    ids[i] = logGetVarId(NAMES[i][0], NAMES[i][1]);
    if (!logVarIdIsValid(ids[i])) {
      vTaskDelete(NULL);     /* reading it would stop the whole drone. No estimate instead */
      return;
    }
  }
  TickType_t before = xTaskGetTickCount();
  while (1) {
    /* Not vTaskDelayUntil: after a delay, that takes several readings at once to catch up. */
    const TickType_t used = xTaskGetTickCount() - before;
    vTaskDelay(used < M2T(EVERY_MS) ? M2T(EVERY_MS) - used : 1);
    const TickType_t now = xTaskGetTickCount();
    if (now - before >= M2T(TOO_LATE_MS)) {
      windReset();
    }
    before = now;
    const uint64_t start = usecTimestamp();
    for (int i = 0; i < WIND_INPUTS; i++) {
      reading[i] = logGetFloat(ids[i]);
    }
    /* The drone reports pitch upside down compared with our logs, where plus
     * pushes it forward (kalman_core.c: .pitch = -pitch). */
    reading[1] = -reading[1];
    const windEstimate_t answer = windUpdate(reading);
    windNow = answer.wind;
    windFrom = answer.source;
    windTrusted = answer.trusted;
    tookUs = usecTimestamp() - start;
  }
}

void windStart(void) {
  xTaskCreateStatic(windTask, "WIND", STACK_WORDS, NULL, PRIORITY, stack, &task);
}

LOG_GROUP_START(wind)
LOG_ADD(LOG_FLOAT, speed, &windNow)
LOG_ADD(LOG_UINT8, source, &windFrom)
LOG_ADD(LOG_UINT8, trusted, &windTrusted)
LOG_ADD(LOG_UINT32, tookUs, &tookUs)
LOG_ADD(LOG_UINT32, version, &version)
LOG_GROUP_STOP(wind)
