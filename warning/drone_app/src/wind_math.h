/* The wind estimate for the scout, in plain C. Same math as estimator/wind.py.
 *
 * Nothing in this file touches the drone. It only does arithmetic, so the tests
 * can run it on a computer and compare it with the Python version.
 */
#ifndef WIND_MATH_H
#define WIND_MATH_H

#include <stdbool.h>
#include <stdint.h>

#define WIND_INPUTS 15   /* roll, pitch, yaw, gyro x y z, acc x y z, motor 1 to 4, vx, vy */

typedef enum { WIND_NONE = 0, WIND_PHYSICS = 1, WIND_NETWORK = 2 } windSource_t;

typedef struct {
  float wind;            /* m/s downwind. Only means something if source isn't WIND_NONE */
  windSource_t source;
  bool trusted;          /* false outside the winds we trained on */
} windEstimate_t;

/* Start collecting again. Call it if a reading was missed. */
void windReset(void);

/* Feed it one reading, 100 times a second. */
windEstimate_t windUpdate(const float reading[WIND_INPUTS]);

#endif
