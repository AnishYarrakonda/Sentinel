// Runs the real rig_controller.ino on a computer. Each line it reads is one step:
//   > g 300      type this to the board
//   + 250        let 250 ms go by
//   open 80      the flaps take 80 ms to open fully (-1: they are stuck)
//   wind 300 180 what the wind sensor's two pins read (-1: that wire is off)
//   room 10      free space for sending
//   ?            show the servo angle, the fan signal (0 to 320) and the time
#include "Arduino.h"
#include "Servo.h"

uint16_t TCCR1A, TCCR1B, TCNT1, ICR1, OCR1A;
PretendSerial Serial;
static uint64_t now_us = 4294000000ULL;   // the clock goes back to zero 1 second from now
static uint64_t turned_us = 0;
static int opening_ms = 80;
static int wind_pins[2] = {-1, -1};
static bool pulled_up[2];

unsigned long micros() { return (uint32_t)now_us; }
unsigned long millis() { return (uint32_t)(now_us / 1000); }

#include "rig_controller.ino"

void Servo::write(int degrees) {
  if (degrees != angle) turned_us = now_us;
  angle = degrees;
}

int digitalRead(int) {                    // the only pin it reads is the flap switch
  bool open = flapServo.angle == SERVO_OPEN_DEG && opening_ms >= 0 &&
              now_us - turned_us >= (uint64_t)opening_ms * 1000;
  return open ? LOW : HIGH;
}

void pinMode(int pin, int mode) {
  if (pin == A0 || pin == A1) pulled_up[pin - A0] = (mode == INPUT_PULLUP);
}

int analogRead(int pin) {                 // a loose wire shows 280, which looks like calm air
  int value = wind_pins[pin - A0];
  return value >= 0 ? value : pulled_up[pin - A0] ? 1020 : 280;
}

int main() {
  char line[200];
  setup();
  while (fgets(line, sizeof line, stdin)) {
    if (line[0] == '>') {
      for (char *c = line + 2; *c; c++) Serial.in.push_back(*c);
      loop();
    } else if (line[0] == '+') {
      for (int left = atoi(line + 1) * 10; left > 0; left--) { now_us += 100; loop(); }
    } else if (line[0] == 'o') {
      opening_ms = atoi(line + 4);
    } else if (line[0] == 'w') {
      sscanf(line, "wind %d %d", &wind_pins[0], &wind_pins[1]);
    } else if (line[0] == 'r') {
      Serial.room = atoi(line + 5);
    } else if (line[0] == '?') {
      printf("STATE %d %d %u\n", flapServo.angle, OCR1A, micros());
    }
  }
}
