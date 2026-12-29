// Lands the drone by itself when it stops hearing the computer.
//
// The computer says "still here" 5 times a second. If that stops while the drone is
// flying, this comes down gently on the spot, stops the motors on the floor and locks
// them. It only stops the motors when it reads as down, or 3 seconds after it should
// have been.
//
// It does nothing until the first "still here", and it can't start a motor: it only
// sends a flying command while the drone is already in the air. The computer's emergency
// stop still works at every moment, if the drone can hear it.

#include <math.h>
#include <string.h>

#include "app.h"
#include "app_channel.h"
#include "FreeRTOS.h"
#include "commander.h"
#include "crtp_supervisor.h"
#include "log.h"
#include "supervisor.h"
#include "task.h"

#include "landing.h"

#define EVERY_MS 10
#define HOLD_AFTER_MS 400      // no command this long: stay here. The maker's software lets
                               // go of the spot at 500 ms and stops the motors at 2000 ms
#define LEAST_WAIT_MS 500      // refuse settings outside these
#define MOST_WAIT_MS 1500
#define LEAST_SPEED_MM_S 50
#define MOST_SPEED_MM_S 500
#define TRAILS_MS 500          // the drone trails the height it's given by about this long
#define ON_THE_FLOOR_M 0.10f
#define SLOW_LANDING_MS 3000   // extra time if it isn't down when it should be
#define LOST_SPOT_M 0.5f       // this far from the spot it holds: its position can't be right
#define STOPPED_MS 3000        // keep the motors stopped this long, then lock them

// The same letters and numbers are in warning/packets.py.
typedef struct {
  char kind;                   // 'L'
  uint16_t wait_ms;            // land after this long without hearing the computer
  uint16_t speed_mm_s;         // how fast to come down
} __attribute__((packed)) StillHere;

typedef struct {
  char kind;                   // 'L'
  uint8_t doing;
  uint16_t wait_ms;
  uint16_t speed_mm_s;
} __attribute__((packed)) Answer;

enum { OFF = 0, WATCHING = 1, HOLDING = 2, LANDING = 3, STOPPED = 4, LOCKED = 5 };

static uint8_t doing = OFF;
static StillHere asked;
static uint32_t heardMs, startedMs, steppedMs;
static float spotX, spotY, startHeight, heading;
static bool onlyLevel;         // it doesn't know where it is sideways, so only stay level

static uint32_t nowMs(void) {
  return T2M(xTaskGetTickCount());
}

static float reading(const char *name) {
  return logGetFloat(logGetVarId("stateEstimate", name));
}

static void start(uint8_t next) {
  doing = next;
  startedMs = nowMs();
}

void landingHear(const uint8_t *data, size_t length) {
  if (length != sizeof(StillHere)) {
    return;
  }
  StillHere message;
  memcpy(&message, data, sizeof(message));
  if (message.wait_ms >= LEAST_WAIT_MS && message.wait_ms <= MOST_WAIT_MS &&
      message.speed_mm_s >= LEAST_SPEED_MM_S && message.speed_mm_s <= MOST_SPEED_MM_S) {
    asked = message;
    heardMs = nowMs();
    // Once it's landing by itself it keeps landing, even if the computer comes back.
    if (doing == OFF || doing == HOLDING) {
      doing = WATCHING;
    }
  }
  // The computer checks this before anyone can type go.
  Answer answer = {.kind = 'L', .doing = doing,
                   .wait_ms = asked.wait_ms, .speed_mm_s = asked.speed_mm_s};
  appchannelSendDataPacket(&answer, sizeof(answer));
}

static void rememberSpot(void) {
  spotX = reading("x");
  spotY = reading("y");
  startHeight = reading("z");
  heading = reading("yaw");
  onlyLevel = false;
}

// Tell the drone's normal software where to be. The computer's commands count again
// after a hold, but not once the landing has started.
static void goTo(float height, int priority) {
  static setpoint_t goal;
  memset(&goal, 0, sizeof(goal));
  const float offX = reading("x") - spotX, offY = reading("y") - spotY;
  if (!(offX * offX + offY * offY < LOST_SPOT_M * LOST_SPOT_M)) {   // also true if broken
    onlyLevel = true;
  }
  if (onlyLevel) {
    goal.mode.roll = goal.mode.pitch = modeAbs;       // 0 degrees both ways
    goal.mode.yaw = modeVelocity;                     // don't turn
  } else {
    goal.mode.x = goal.mode.y = modeAbs;
    goal.position.x = spotX;
    goal.position.y = spotY;
    goal.mode.yaw = modeAbs;
    goal.attitude.yaw = heading;
  }
  goal.mode.z = modeAbs;
  goal.position.z = height;
  commanderSetSetpoint(&goal, priority);
}

static void stopMotors(void) {
  static setpoint_t nothing;
  memset(&nothing, 0, sizeof(nothing));
  commanderSetSetpoint(&nothing, COMMANDER_PRIORITY_EXTRX);
}

static void land(void) {
  const float seconds = (nowMs() - startedMs) / 1000.0f;
  const float speed = asked.speed_mm_s / 1000.0f, trails = TRAILS_MS / 1000.0f;
  const float needed = startHeight / speed + trails;
  const float height = startHeight - speed * (seconds + trails);
  const bool isDown = seconds > needed && reading("z") < ON_THE_FLOOR_M;
  if (isDown || seconds > needed + SLOW_LANDING_MS / 1000.0f) {
    start(STOPPED);
    stopMotors();
    return;
  }
  goTo(height > 0 ? height : 0, COMMANDER_PRIORITY_EXTRX);
}

void landingStep(void) {
  const uint32_t now = nowMs();
  if (doing == OFF || doing == LOCKED || now - steppedMs < EVERY_MS) {
    return;
  }
  steppedMs = now;
  const bool isLost = now - heardMs >= asked.wait_ms;

  if (doing == WATCHING || doing == HOLDING) {
    if (!supervisorIsFlying()) {
      doing = isLost ? OFF : WATCHING;                // on the floor: leave everything alone
    } else if (!isfinite(reading("z"))) {
      return;                       // it can't land without its height. Nothing we can do
    } else if (isLost && reading("z") < ON_THE_FLOOR_M) {
      start(STOPPED);     // "flying" stays true for 2 s after the motors stop, so check
      stopMotors();
    } else if (isLost) {
      if (doing == WATCHING) {
        rememberSpot();
      }
      startHeight = reading("z");
      start(LANDING);
      land();
    } else if (doing == HOLDING) {
      goTo(startHeight, COMMANDER_PRIORITY_CRTP);
    } else if (commanderGetInactivityTime() > M2T(HOLD_AFTER_MS) &&
               reading("z") >= ON_THE_FLOOR_M) {
      rememberSpot();
      start(HOLDING);
      goTo(startHeight, COMMANDER_PRIORITY_CRTP);
    }
  } else if (doing == LANDING) {
    if (supervisorIsFlying()) {
      land();
    } else {
      start(STOPPED);
      stopMotors();
    }
  } else if (now - startedMs < STOPPED_MS) {
    stopMotors();
  } else {
    crtpSupervisorSetEmergencyStop();   // locked until someone turns it off and on
    doing = LOCKED;
  }
}

LOG_GROUP_START(landing)
/** 0 off, 1 watching, 2 holding, 3 landing by itself, 4 stopped, 5 locked */
LOG_ADD(LOG_UINT8, doing, &doing)
LOG_GROUP_STOP(landing)
