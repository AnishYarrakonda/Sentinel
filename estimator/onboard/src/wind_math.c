/* The wind estimate for the scout, in plain C. See wind_math.h and estimator/wind.py.
 * wind_numbers.h holds the fitted numbers. estimator/export_c.py writes it. */
#include "wind_math.h"

#include <math.h>
#include <string.h>

#include "wind_numbers.h"

#define FULL_MOTOR 65535.0f
#define TO_RADIANS 0.017453292519943295f

static float history[WIND_HISTORY][WIND_INPUTS];   /* oldest first */
static int have = 0;

/* Big arrays live here, not on the task's small stack. */
static float layerIn[WIND_WIDEST];
static float layerOut[WIND_WIDEST];

void windReset(void) {
  have = 0;
}

static bool isKnown(float wind) {
  return wind >= WIND_LOWEST && wind <= WIND_HIGHEST;   /* a broken number says no */
}

static float physicsOne(const float *r) {
  const float roll = r[0] * TO_RADIANS, pitch = r[1] * TO_RADIANS, yaw = r[2] * TO_RADIANS;
  const float aheadX = cosf(yaw) * cosf(pitch), aheadY = sinf(yaw) * cosf(pitch);
  const float leftX = cosf(yaw) * sinf(pitch) * sinf(roll) - sinf(yaw) * cosf(roll);
  const float leftY = sinf(yaw) * sinf(pitch) * sinf(roll) + cosf(yaw) * cosf(roll);
  const float push = (r[6] * leftY - r[7] * aheadY) / (aheadX * leftY - aheadY * leftX);
  const float motor = (r[9] + r[10] + r[11] + r[12]) / (4.0f * FULL_MOTOR);
  return r[13] + (push - PHYSICS_ERROR_G) / (PHYSICS_DRAG * motor);
}

static float network(void) {
  const float *raw = &history[0][0];
  for (int i = 0; i < WIND_HISTORY * WIND_INPUTS; i++) {
    layerIn[i] = (raw[i] - INPUT_MIDDLE[i]) / INPUT_SPREAD[i];
  }
  const float *weight = NET_WEIGHTS;   /* layer by layer, one row for each output */
  const float *bias = NET_BIASES;
  for (int layer = 0; layer < NET_LAYERS; layer++) {
    const int ins = NET_SIZES[layer], outs = NET_SIZES[layer + 1];
    for (int o = 0; o < outs; o++) {
      float sum = *bias++;
      for (int i = 0; i < ins; i++) {
        sum += layerIn[i] * *weight++;
      }
      /* Every layer but the last turns negative numbers into 0. */
      layerOut[o] = (layer < NET_LAYERS - 1 && sum < 0.0f) ? 0.0f : sum;
    }
    memcpy(layerIn, layerOut, outs * sizeof(float));
  }
  return layerIn[0] * WIND_SPREAD + WIND_MIDDLE;
}

windEstimate_t windUpdate(const float reading[WIND_INPUTS]) {
  windEstimate_t answer = {0.0f, WIND_NONE, false};
  for (int i = 0; i < WIND_INPUTS; i++) {
    const bool motorOff = i >= 9 && i <= 12 && reading[i] <= 0.0f;
    if (!isfinite(reading[i]) || motorOff) {
      windReset();
      return answer;
    }
  }
  if (have == WIND_HISTORY) {
    memmove(history[0], history[1], (WIND_HISTORY - 1) * sizeof(history[0]));
    have--;
  }
  memcpy(history[have++], reading, sizeof(history[0]));

  if (WIND_USE_NETWORK && have == WIND_HISTORY) {
    const float wind = network();
    if (isKnown(wind)) {
      return (windEstimate_t){wind, WIND_NETWORK, true};
    }
  }
  if (have < WIND_AVERAGE) {
    return answer;
  }
  float sum = 0.0f;
  for (int i = have - WIND_AVERAGE; i < have; i++) {
    sum += physicsOne(history[i]);
  }
  answer.wind = sum / WIND_AVERAGE;
  answer.source = WIND_PHYSICS;
  answer.trusted = isKnown(answer.wind);
  return answer;
}
