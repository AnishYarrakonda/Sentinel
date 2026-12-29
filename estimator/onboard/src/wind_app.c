/* Runs the wind estimate on the scout, 100 times a second.
 *
 * It only reads sensors and shares its answer as log values. It never sends a
 * command to the motors or changes how the drone flies. Sending the warning is
 * the warning code's job.
 *
 * NOT TESTED ON A DRONE. It compiles for the Crazyflie, and its math is tested
 * on a computer.
 */
#include "FreeRTOS.h"
#include "task.h"

#include "app.h"
#include "log.h"
#include "usec_time.h"

#include "wind_math.h"
#include "wind_numbers.h"

static float windNow = 0.0f;
static uint8_t windFrom = WIND_NONE;
static uint8_t windTrusted = 0;
static uint32_t tookUs = 0;                      /* how long one estimate took */
static uint32_t version = WIND_FINGERPRINT;      /* which fitted file this is */

/* The same order as INPUTS in estimator/wind.py. */
static const char *const NAMES[WIND_INPUTS][2] = {
  {"stateEstimate", "roll"}, {"stateEstimate", "pitch"}, {"stateEstimate", "yaw"},
  {"gyro", "x"}, {"gyro", "y"}, {"gyro", "z"},
  {"acc", "x"}, {"acc", "y"}, {"acc", "z"},
  {"motor", "m1"}, {"motor", "m2"}, {"motor", "m3"}, {"motor", "m4"},
  {"stateEstimate", "vx"}, {"stateEstimate", "vy"},
};

void appMain() {
  static logVarId_t ids[WIND_INPUTS];
  static float reading[WIND_INPUTS];
  for (int i = 0; i < WIND_INPUTS; i++) {
    ids[i] = logGetVarId(NAMES[i][0], NAMES[i][1]);
  }
  TickType_t last = xTaskGetTickCount();
  while (1) {
    vTaskDelayUntil(&last, M2T(10));
    const uint64_t start = usecTimestamp();
    for (int i = 0; i < WIND_INPUTS; i++) {
      reading[i] = logGetFloat(ids[i]);
    }
    /* The drone reports pitch upside down compared with our logs, where plus
     * pushes it forward (kalman_core.c: .pitch = -pitch). */
    reading[1] = -reading[1];
    const windEstimate_t now = windUpdate(reading);
    windNow = now.wind;
    windFrom = now.source;
    windTrusted = now.trusted;
    tookUs = usecTimestamp() - start;
  }
}

LOG_GROUP_START(wind)
LOG_ADD(LOG_FLOAT, speed, &windNow)
LOG_ADD(LOG_UINT8, source, &windFrom)
LOG_ADD(LOG_UINT8, trusted, &windTrusted)
LOG_ADD(LOG_UINT32, tookUs, &tookUs)
LOG_ADD(LOG_UINT32, version, &version)
LOG_GROUP_STOP(wind)
