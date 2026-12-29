// Carries gust warnings between the two drones and the computer.
//
// This file never touches the motors. It only passes messages along and writes down
// when. landing.c, in the same app, lands the drone if the computer goes quiet.
// Both drones run the same app. The letters match warning/packets.py.
//
// Times are the drone's own milliseconds since it turned on, the same clock the drone
// stamps on its readings, so the computer can line them up.

#include <string.h>

#include "app.h"
#include "app_channel.h"
#include "FreeRTOS.h"
#include "queue.h"
#include "radiolink.h"
#include "task.h"

#include "landing.h"
#include "warning_app.h"
#include "wind_app.h"

#define OUR_PORT 7          // so other drone to drone messages don't get mixed in
#define ROUTE_OFF 0
#define ROUTE_COMPUTER 1
#define ROUTE_DRONE_TO_DRONE 2

// One message waiting for the app's task to deal with it.
typedef struct {
  char kind;                // 'A' it arrived from the other drone, 'O' our own warning
  uint32_t time_ms;
  uint8_t warning[WARNING_BYTES];
} Note;

typedef struct {
  char kind;
  uint32_t time_ms;
  uint8_t warning[WARNING_BYTES];
} __attribute__((packed)) ToComputer;   // 29 bytes. At most 30 fit

typedef struct {
  char kind;
  uint8_t route;
  uint16_t hold_ms;
} __attribute__((packed)) SetUp;

static QueueHandle_t notes;
static uint8_t route = ROUTE_OFF;
static uint16_t holdMs = 0;

static bool isWaiting = false;     // our own warning, held back until sendAtMs
static uint32_t sendAtMs;
static uint8_t waiting[WARNING_BYTES];

static uint32_t nowMs(void) {
  return T2M(xTaskGetTickCount());
}

static void tellComputer(char kind, uint32_t timeMs, const uint8_t *warning) {
  ToComputer message = {.kind = kind, .time_ms = timeMs};
  memcpy(message.warning, warning, WARNING_BYTES);
  appchannelSendDataPacket(&message, sizeof(message));   // drops it instead of waiting
}

static void tellOtherDrone(const uint8_t *warning) {
  static P2PPacket packet;
  packet.port = OUR_PORT;
  packet.size = WARNING_BYTES;
  memcpy(packet.data, warning, WARNING_BYTES);
  radiolinkSendP2PPacketBroadcast(&packet);
}

static void leaveNote(char kind, const uint8_t *warning) {
  if (!notes) {
    return;
  }
  Note note = {.kind = kind, .time_ms = nowMs()};
  memcpy(note.warning, warning, WARNING_BYTES);
  xQueueSend(notes, &note, 0);
}

// Runs in the radio's own task, so it only leaves a note.
static void heardOtherDrone(P2PPacket *packet) {
  if (packet->port == OUR_PORT && packet->size == WARNING_BYTES) {
    leaveNote('A', packet->data);
  }
}

void warningSendOwn(const uint8_t *warning) {
  leaveNote('O', warning);
}

static void handleOwn(const Note *note) {
  if (route == ROUTE_OFF) {
    return;
  }
  tellComputer('S', note->time_ms, note->warning);
  if (route != ROUTE_DRONE_TO_DRONE) {
    return;                        // the computer passes it on
  }
  if (holdMs == 0) {
    tellOtherDrone(note->warning);
    return;
  }
  if (isWaiting) {
    tellOtherDrone(waiting);       // don't lose the one already waiting
  }
  memcpy(waiting, note->warning, WARNING_BYTES);
  sendAtMs = note->time_ms + holdMs;
  isWaiting = true;
}

static void handleComputer(const uint8_t *data, size_t length) {
  if (data[0] == 'L') {
    landingHear(data, length);
    return;
  }
  if (data[0] == 'C' && length == sizeof(SetUp)) {
    SetUp setUp;
    memcpy(&setUp, data, sizeof(setUp));
    route = setUp.route;
    holdMs = setUp.hold_ms;
    isWaiting = false;
    appchannelSendDataPacket(&setUp, sizeof(setUp));     // the same bytes back mean "done"
    return;
  }
  if (length != 1 + WARNING_BYTES) {
    return;
  }
  const uint8_t *warning = &data[1];
  if (data[0] == 'U') {
    leaveNote('O', warning);
  } else if (data[0] == 'F') {
    const uint32_t timeMs = nowMs();
    tellOtherDrone(warning);
    tellComputer('P', timeMs, warning);
  } else if (data[0] == 'W') {
    tellComputer('A', nowMs(), warning);
  }
}

// One turn of the loop. Separate from appMain so our tests can run it on a computer.
void warningStep(void) {
  uint8_t data[APPCHANNEL_MTU];
  const size_t length = appchannelReceiveDataPacket(data, sizeof(data), 0);
  if (length > 0) {
    handleComputer(data, length);
  }
  Note note;
  while (xQueueReceive(notes, &note, 0) == pdTRUE) {
    if (note.kind == 'O') {
      handleOwn(&note);
    } else {
      tellComputer(note.kind, note.time_ms, note.warning);
    }
  }
  if (isWaiting && (int32_t)(nowMs() - sendAtMs) >= 0) {
    isWaiting = false;
    tellOtherDrone(waiting);
  }
}

void warningStart(void) {
  notes = xQueueCreate(8, sizeof(Note));
  p2pRegisterCB(heardOtherDrone);
}

void appMain(void) {
  warningStart();
#ifdef WITH_WIND          // see Kbuild
  windStart();            // a task of its own, so it can't hold up this loop
#endif
  while (1) {
    landingStep();
    warningStep();
    vTaskDelay(M2T(1));
  }
}
