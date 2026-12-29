/*
  ===========================================================================
  SENTINEL  -  rig_controller.ino   (version 1.3)
  Board: Arduino Mega 2560
  ===========================================================================

  WHAT THIS DOES (plain English)
  ------------------------------
  This is the "brain" of the indoor gust rig. It does five jobs:
    1. Sets the speed of ALL 35 fans at once (one shared speed signal on
       pin 11, at 25 kHz, which is what 4-pin PC fans expect).
    2. Opens and closes the 9 flaps by turning ONE servo (pin 8).
    3. Counts the speed (tach) pulses from the 3 fan hubs (pins 2, 3, 18)
       so it can report RPM and say when the fans have "settled".
    4. Watches the microswitch on flap 9 (pin 22) so it can say exactly
       when the flaps reached fully open.
    5. Reads the wind sensor (pins A0 and A1) 100 times a second, on the
       same clock as the flap times. Off until the computer asks for it.

  It only does things when the ground computer (or you, in the Serial
  Monitor) sends a command. It never talks to the drones or their radio.

  HOW TO USE IT
  -------------
  - Upload it, open Serial Monitor, set the baud rate to 115200 and the
    line ending to "Newline".
  - Type a command and press Enter. Type  h  to see the list:
        h            help
        f <0-100>    set fan speed in percent (all fans together)
        o            open flaps and hold them open
        c            close flaps
        g <ms>       one gust: open, wait <ms> milliseconds, close
        s            status (fan %, 3 RPMs, settled, flaps, switch)
        t            what time is it? (this board's own clock, microseconds)
        k            "keep going, I'm still here" (no reply)
        w <0|1>      wind sensor readings off / on
        x            STOP: flaps closed, fans 0 %
  - Every reply starts with a tag (OK, ERR, INFO, STATUS, EVT, GUST,
    FAULT) so a computer program can read it too.

  WHAT YOU MAY NEED TO CHANGE
  ---------------------------
  Only the block marked "CHANGE THESE AFTER BENCH CALIBRATION" below.
  The servo angles there are placeholders - find the real ones on the bench
  (servo connected, NO belts) before connecting the flaps.

  NEW IN VERSION 1.3 (28 Dec 2026)
  --------------------------------
  - w 1 sends the wind sensor's two raw numbers 100 times a second:
        WIND,<time in us>,<OUT 0-1023>,<TMP 0-1023>
    -1 means nothing is connected to that pin. The computer turns the numbers
    into wind speed, so a new calibration never needs a new upload.

  NEW IN VERSION 1.2 (28 Dec 2026)
  --------------------------------
  - During a gust, EVT,SWITCH is sent the moment the flaps are fully open.
    Version 1.1 kept it until the gust was over, which made the reference
    warning late.
  - t answers with the time, so the computer can line up the clocks.
  - If the fans are on or the flaps are open and no command comes for
    1 second, everything stops by itself (FAULT,QUIET). So in the Serial
    Monitor  f 30  only runs for 1 second. Use  python -m rig.bench console
    instead. It keeps telling this board that someone is there.

  SAFETY (project rules)
  ----------------------
  - On boot, and on any fault: flaps CLOSED, fans OFF (0 %).
  - Bench function checks only until the SRC approves the project.
    No measuring, no data logging, no flying before approval.
  - This program does NOT log data or schedule gusts. The ground computer
    does that (later, separate program).
  ===========================================================================
*/

#include <Servo.h>   // built-in Arduino library (the only library used)

// ===========================================================================
//  CHANGE THESE AFTER BENCH CALIBRATION
// ===========================================================================
const int SERVO_CLOSED_DEG = 40;    // servo angle where all flaps are shut (placeholder)
const int SERVO_OPEN_DEG   = 75;    // servo angle where flaps are fully open (placeholder)

const unsigned long SWITCH_TIMEOUT_MS = 500;   // open command -> switch must close within this
const unsigned int  GUST_MIN_MS = 50;          // shortest gust allowed
const unsigned int  GUST_MAX_MS = 2000;        // longest gust allowed
const int           FAN_PCT_MAX = 100;         // highest fan speed allowed (percent)

const unsigned long QUIET_STOP_MS = 1000;      // no command for this long -> stop everything

const unsigned long TACH_STABLE_WINDOW_MS     = 2000;  // RPMs must stay steady this long ...
const unsigned long TACH_STABLE_TOLERANCE_PCT = 3;     // ... within this % of their average
// ===========================================================================
//  END OF CALIBRATION BLOCK
// ===========================================================================

// ----- Pins (Arduino Mega 2560) -------------------------------------------
const uint8_t PIN_FAN_PWM   = 11;   // Timer1 output OC1A - goes to all 3 fan hubs
const uint8_t PIN_SERVO     = 8;    // flap servo signal
const uint8_t PIN_TACH_1    = 2;    // hub 1 tach (external interrupt)
const uint8_t PIN_TACH_2    = 3;    // hub 2 tach (external interrupt)
const uint8_t PIN_TACH_3    = 18;   // hub 3 tach (external interrupt)
const uint8_t PIN_SWITCH    = 22;   // flap-open microswitch, LOW = fully open
const uint8_t PIN_LED       = 13;   // built-in LED, on = flaps open
const uint8_t PIN_WIND_OUT  = A0;   // wind sensor OUT (0 to 3.3 V)
const uint8_t PIN_WIND_TMP  = A1;   // wind sensor TMP (its own thermometer)

// ----- Serial ---------------------------------------------------------------
const unsigned long SERIAL_BAUD = 115200;
const uint8_t       LINE_BUFFER_SIZE = 24;     // longest command line we accept

// ----- Fan PWM (Timer1) -----------------------------------------------------
// 16 MHz clock, no prescaler, "phase correct" mode counts up to TOP and back
// down, so frequency = 16,000,000 / (2 * TOP) = 16,000,000 / 640 = 25,000 Hz.
const uint16_t FAN_PWM_TOP = 320;

// ----- Tach / RPM -----------------------------------------------------------
const uint8_t       NUM_HUBS               = 3;
const unsigned long TACH_PULSES_PER_REV    = 2;      // standard for PC fans
const unsigned long TACH_SAMPLE_MS         = 250;    // how often we take a tach snapshot
const unsigned long TACH_RPM_WINDOW_MS     = 1000;   // RPM is averaged over this rolling window
// Pulses closer together than this are treated as electrical noise and ignored.
// 1500 us apart would be 20,000 RPM - far above what these fans can do.
const unsigned long TACH_MIN_PULSE_GAP_US  = 1500;
const unsigned long MICROS_PER_MINUTE      = 60000000UL;

// ----- Wind sensor ----------------------------------------------------------
const unsigned long WIND_EVERY_US = 10000;   // 100 readings a second
const uint8_t       WIND_RING_SIZE = 64;     // readings kept while the line is busy (0.6 s)
// With the pin's weak pull-up on, an open wire reads almost 1023. A sensor holds
// its own voltage, at most 3.3 V, which is 675.
const int           NOTHING_CONNECTED_ABOVE = 900;
// Only talk about the wind if this much room is free, so it never makes us wait.
const int           WIND_LINE_ROOM = 40;

// Derived sizes (do not edit - change the times above instead)
const uint8_t RPM_RING_SIZE      = (uint8_t)(TACH_RPM_WINDOW_MS / TACH_SAMPLE_MS + 1);
const uint8_t STABLE_SAMPLES     = (uint8_t)(TACH_STABLE_WINDOW_MS / TACH_SAMPLE_MS);

static_assert(TACH_RPM_WINDOW_MS % TACH_SAMPLE_MS == 0,
              "TACH_RPM_WINDOW_MS must be a multiple of TACH_SAMPLE_MS");
static_assert(TACH_STABLE_WINDOW_MS % TACH_SAMPLE_MS == 0,
              "TACH_STABLE_WINDOW_MS must be a multiple of TACH_SAMPLE_MS");
static_assert(STABLE_SAMPLES >= 2 && STABLE_SAMPLES <= 40,
              "TACH_STABLE_WINDOW_MS out of sensible range");

const unsigned long US_PER_MS    = 1000UL;
const unsigned long PERCENT_FULL = 100UL;   // 100 % (duty-cycle and tolerance maths)

// ===========================================================================
//  Types (kept up here, before any function, because the Arduino IDE
//  auto-writes function declarations near the top of the file and they
//  need these names to already exist)
// ===========================================================================
enum FlapMode {
  MODE_CLOSED,      // flaps shut
  MODE_HELD_OPEN,   // opened with 'o', stays open until 'c' or 'x'
  MODE_GUST         // opened by 'g', will close by itself
};

struct WindReading {
  unsigned long us;
  int out;          // 0 to 1023, or -1 if nothing is connected
  int tmp;
};

enum NumberResult { NUM_OK, NUM_MISSING, NUM_BAD };   // result of reading a number

// ===========================================================================
//  State
// ===========================================================================
Servo flapServo;

// --- Fans ---
int fanPercent = 0;

// --- Tach (changed inside interrupts, so they must be 'volatile') ---
volatile unsigned long tachCount[NUM_HUBS]  = {0, 0, 0};
volatile unsigned long tachLastUs[NUM_HUBS] = {0, 0, 0};

// Snapshots of (pulse count, time of last pulse) taken every TACH_SAMPLE_MS.
unsigned long snapCount[NUM_HUBS][RPM_RING_SIZE];
unsigned long snapLastUs[NUM_HUBS][RPM_RING_SIZE];
uint8_t       snapIndex  = 0;     // where the NEXT snapshot goes
uint8_t       snapFilled = 0;     // how many snapshots are valid so far
unsigned long lastSampleMs = 0;

unsigned long rpm[NUM_HUBS] = {0, 0, 0};

// Recent RPM history used to decide "settled".
unsigned long rpmHistory[NUM_HUBS][STABLE_SAMPLES];
uint8_t       historyIndex  = 0;
uint8_t       historyFilled = 0;

// --- Flaps / gust state machine ---
FlapMode flapMode = MODE_CLOSED;

unsigned long openCmdUs        = 0;      // micros() when the last open was commanded
bool          waitingForSwitch = false;  // true until switch closes or times out
bool          switchSeen       = false;  // did the switch close after the last open?
unsigned long switchUs         = 0;      // micros() when it closed

unsigned long gustId     = 0;            // counts up from 1 since boot
unsigned int  gustMs     = 0;            // length of the running gust
unsigned long gustHoldUs = 0;            // same, in microseconds

// --- Wind sensor ---
bool          windOn = false;
unsigned long lastWindUs = 0;
WindReading   windRing[WIND_RING_SIZE];
uint8_t       windFirst = 0;      // the oldest reading that wasn't sent yet
uint8_t       windCount = 0;

// --- Serial input ---
char    lineBuffer[LINE_BUFFER_SIZE];
uint8_t lineLength   = 0;
bool    lineOverflow = false;
unsigned long lastHeardMs = 0;    // millis() when the last whole line came in

// ===========================================================================
//  Tach interrupts - keep these tiny
// ===========================================================================
static inline void countTachPulse(uint8_t hub) {
  unsigned long now = micros();
  // Ignore glitches that come too soon after the previous pulse.
  if (now - tachLastUs[hub] >= TACH_MIN_PULSE_GAP_US) {
    tachCount[hub]++;
    tachLastUs[hub] = now;
  }
}
void onTach1() { countTachPulse(0); }
void onTach2() { countTachPulse(1); }
void onTach3() { countTachPulse(2); }

// ===========================================================================
//  Fans
// ===========================================================================

// Set up Timer1 for 25 kHz PWM on pin 11 (OC1A). We set the registers
// ourselves because analogWrite() only gives ~490 Hz, which fans don't like.
void setupFanPwm() {
  pinMode(PIN_FAN_PWM, OUTPUT);
  digitalWrite(PIN_FAN_PWM, LOW);            // fans off while we configure

  TCCR1A = 0;                                // clear Arduino's default setup
  TCCR1B = 0;
  TCNT1  = 0;
  ICR1   = FAN_PWM_TOP;                      // TOP -> sets the 25 kHz frequency
  OCR1A  = 0;                                // 0 % duty = fans off
  // Mode 10 (phase correct PWM, TOP = ICR1): WGM13 + WGM11.
  // COM1A1 = normal (non-inverted) PWM on OC1A (pin 11).
  TCCR1A = _BV(COM1A1) | _BV(WGM11);
  TCCR1B = _BV(WGM13) | _BV(CS10);           // CS10 = no prescaler, start timer
}

// One shared speed for every fan (project rule: no per-column control).
// NOTE: never call analogWrite() or digitalWrite() on pin 11 after setup -
// that would disconnect the timer from the pin.
void setFanPercent(int pct) {
  if (pct < 0) pct = 0;
  if (pct > FAN_PCT_MAX) pct = FAN_PCT_MAX;
  fanPercent = pct;
  OCR1A = (uint16_t)(((unsigned long)pct * FAN_PWM_TOP) / PERCENT_FULL);
  historyFilled = 0;   // speed changed, so "settled" must be earned again
  historyIndex  = 0;
}

// ===========================================================================
//  Tach -> RPM and "settled"
// ===========================================================================

// RPM over the rolling window: number of pulses in the window, divided by the
// exact time between the first and last of those pulses. Timing pulse-to-pulse
// (instead of just counting) avoids a jumpy +/-30 RPM reading.
void computeRpms() {
  if (snapFilled < RPM_RING_SIZE) {          // not a full window yet (first second)
    for (uint8_t h = 0; h < NUM_HUBS; h++) rpm[h] = 0;
    return;
  }
  uint8_t newest = (snapIndex + RPM_RING_SIZE - 1) % RPM_RING_SIZE;
  uint8_t oldest = snapIndex;                // ring is full, so next slot = oldest

  for (uint8_t h = 0; h < NUM_HUBS; h++) {
    unsigned long pulses = snapCount[h][newest] - snapCount[h][oldest];
    unsigned long spanUs = snapLastUs[h][newest] - snapLastUs[h][oldest];
    if (pulses == 0 || spanUs == 0 || snapCount[h][oldest] == 0) {
      rpm[h] = 0;                            // no pulses (or no earlier pulse to time from)
    } else {
      float revsPerMinute = ((float)pulses * (float)MICROS_PER_MINUTE) /
                            ((float)spanUs * (float)TACH_PULSES_PER_REV);
      rpm[h] = (unsigned long)(revsPerMinute + 0.5f);
    }
  }
}

void updateSettledHistory() {
  for (uint8_t h = 0; h < NUM_HUBS; h++) rpmHistory[h][historyIndex] = rpm[h];
  historyIndex = (historyIndex + 1) % STABLE_SAMPLES;
  if (historyFilled < STABLE_SAMPLES) historyFilled++;
}

// Called from loop(). Every TACH_SAMPLE_MS it takes a snapshot of each hub's
// pulse count and updates the RPMs and the settled history.
void updateTach() {
  unsigned long nowMs = millis();
  if (nowMs - lastSampleMs < TACH_SAMPLE_MS) return;
  lastSampleMs += TACH_SAMPLE_MS;
  if (nowMs - lastSampleMs >= TACH_SAMPLE_MS) lastSampleMs = nowMs;  // catch up if we fell behind

  // Copy the interrupt counters safely (they are 4 bytes; an interrupt
  // could change them halfway through reading otherwise).
  unsigned long countNow[NUM_HUBS];
  unsigned long lastUsNow[NUM_HUBS];
  noInterrupts();
  for (uint8_t h = 0; h < NUM_HUBS; h++) {
    countNow[h]  = tachCount[h];
    lastUsNow[h] = tachLastUs[h];
  }
  interrupts();

  for (uint8_t h = 0; h < NUM_HUBS; h++) {
    snapCount[h][snapIndex]  = countNow[h];
    snapLastUs[h][snapIndex] = lastUsNow[h];
  }
  snapIndex = (snapIndex + 1) % RPM_RING_SIZE;
  if (snapFilled < RPM_RING_SIZE) snapFilled++;

  computeRpms();
  updateSettledHistory();
}

// "Settled" = fans are on, and for the whole stable window every hub's RPM
// stayed within TACH_STABLE_TOLERANCE_PCT of that hub's own average.
bool fansSettled() {
  if (fanPercent <= 0) return false;
  if (historyFilled < STABLE_SAMPLES) return false;

  for (uint8_t h = 0; h < NUM_HUBS; h++) {
    unsigned long sum = 0;
    for (uint8_t i = 0; i < STABLE_SAMPLES; i++) sum += rpmHistory[h][i];
    unsigned long avg = sum / STABLE_SAMPLES;
    if (avg == 0) return false;              // a hub reading 0 RPM is never "settled"

    unsigned long allowed = (avg * TACH_STABLE_TOLERANCE_PCT) / PERCENT_FULL;
    for (uint8_t i = 0; i < STABLE_SAMPLES; i++) {
      unsigned long r = rpmHistory[h][i];
      unsigned long diff = (r > avg) ? (r - avg) : (avg - r);
      if (diff > allowed) return false;
    }
  }
  return true;
}

// ===========================================================================
//  Flaps
// ===========================================================================

bool switchPressed() {
  return digitalRead(PIN_SWITCH) == LOW;     // LOW = flaps fully open
}

// Command the flaps open and start watching for the microswitch.
// Returns the micros() time of the command.
unsigned long commandFlapsOpen() {
  flapServo.write(SERVO_OPEN_DEG);
  openCmdUs = micros();
  digitalWrite(PIN_LED, HIGH);
  waitingForSwitch = true;
  switchSeen = false;
  return openCmdUs;
}

// Command the flaps closed. Returns the micros() time of the command.
unsigned long commandFlapsClosed() {
  flapServo.write(SERVO_CLOSED_DEG);
  unsigned long t = micros();
  digitalWrite(PIN_LED, LOW);
  waitingForSwitch = false;
  flapMode = MODE_CLOSED;
  return t;
}

// Safe state: flaps closed, fans 0 %. Returns the close-command time.
unsigned long stopEverything() {
  setFanPercent(0);
  return commandFlapsClosed();
}

// The one summary line printed at the end of every gust (normal end, 'c',
// 'x' or a fault), so the computer always gets exactly one per gust id.
void printGustSummary(unsigned long closeUs) {
  Serial.print(F("GUST,"));
  Serial.print(gustId);       Serial.print(',');
  Serial.print(gustMs);       Serial.print(',');
  Serial.print(openCmdUs);    Serial.print(',');
  if (switchSeen) Serial.print(switchUs); else Serial.print(F("-1"));
  Serial.print(',');
  Serial.println(closeUs);
}

// Called every loop(). Non-blocking: checks the switch, the switch timeout,
// and whether a running gust has reached its close time.
void updateFlaps() {
  unsigned long now = micros();

  if (waitingForSwitch) {
    if (switchPressed()) {
      waitingForSwitch = false;
      switchSeen = true;
      switchUs = now;
      // Say it right away, also during a gust. This is time zero, and the
      // reference warning needs it while the gust is still on its way.
      Serial.print(F("EVT,SWITCH,"));
      Serial.println(switchUs);
    } else if (now - openCmdUs >= SWITCH_TIMEOUT_MS * US_PER_MS) {
      // Flaps did not reach fully open in time: something is stuck or broken.
      // Project rule 5: on any fault, flaps closed and fans off.
      bool wasGust = (flapMode == MODE_GUST);
      unsigned long closeUs = stopEverything();
      Serial.println(F("FAULT,SWITCH_TIMEOUT"));
      if (wasGust) printGustSummary(closeUs);
      return;
    }
  }

  if (flapMode == MODE_GUST && (now - openCmdUs) >= gustHoldUs) {
    unsigned long closeUs = commandFlapsClosed();
    printGustSummary(closeUs);
  }
}

// Called every loop(). If the computer froze or the cable came out, nobody can
// send 'x' any more, so stop by ourselves. When all is already off, stay quiet.
void updateQuietStop() {
  bool somethingIsOn = fanPercent > 0 || flapMode != MODE_CLOSED;
  if (!somethingIsOn || millis() - lastHeardMs <= QUIET_STOP_MS) return;
  bool wasGust = (flapMode == MODE_GUST);
  unsigned long closeUs = stopEverything();  // stop first, talk after
  Serial.println(F("FAULT,QUIET"));
  if (wasGust) printGustSummary(closeUs);
}

// ===========================================================================
//  Wind sensor
// ===========================================================================

// One pin, or -1 if no sensor holds it. A loose wire can show any number, also
// one that looks like calm air, so every reading checks for that.
int readWindPin(uint8_t pin) {
  analogRead(pin);                           // the first one after a switch can be off
  int value = analogRead(pin);
  pinMode(pin, INPUT_PULLUP);
  int pulled = analogRead(pin);
  pinMode(pin, INPUT);
  return pulled > NOTHING_CONNECTED_ABOVE ? -1 : value;
}

// Called every loop(). Takes a reading 100 times a second (about 0.7 ms each)
// and sends it when there is room. While the flaps are opening it only stores
// them, so nothing stands in front of the flap switch message.
void updateWind() {
  if (!windOn) return;
  unsigned long now = micros();
  if (now - lastWindUs >= WIND_EVERY_US) {
    lastWindUs += WIND_EVERY_US;
    if (now - lastWindUs >= WIND_EVERY_US) lastWindUs = now;   // catch up if we fell behind
    if (windCount == WIND_RING_SIZE) {       // full: the oldest one is lost
      windFirst = (windFirst + 1) % WIND_RING_SIZE;
      windCount--;
    }
    WindReading &r = windRing[(windFirst + windCount) % WIND_RING_SIZE];
    r.us  = now;
    r.out = readWindPin(PIN_WIND_OUT);
    r.tmp = readWindPin(PIN_WIND_TMP);
    windCount++;
  }
  if (windCount > 0 && !waitingForSwitch && Serial.availableForWrite() >= WIND_LINE_ROOM) {
    WindReading &r = windRing[windFirst];
    Serial.print(F("WIND,"));
    Serial.print(r.us);   Serial.print(',');
    Serial.print(r.out);  Serial.print(',');
    Serial.println(r.tmp);
    windFirst = (windFirst + 1) % WIND_RING_SIZE;
    windCount--;
  }
}

// ===========================================================================
//  Serial commands
// ===========================================================================

// Read a whole number from text like "  300 ". Nothing else may follow it.
NumberResult parseNumber(const char *text, long &value) {
  while (*text == ' ') text++;
  if (*text == '\0') return NUM_MISSING;
  char *end;
  value = strtol(text, &end, 10);
  if (end == text) return NUM_BAD;
  while (*end == ' ') end++;
  if (*end != '\0') return NUM_BAD;
  return NUM_OK;
}

// True if nothing but spaces is left (for commands that take no value).
bool onlySpaces(const char *text) {
  while (*text == ' ') text++;
  return *text == '\0';
}

void replyNumberError(NumberResult r) {
  if (r == NUM_MISSING) Serial.println(F("ERR,MISSING_VALUE"));
  else                  Serial.println(F("ERR,BAD_NUMBER"));
}

void printHelp() {
  Serial.println(F("INFO,commands (one per line, then Enter):"));
  Serial.println(F("INFO,h          help"));
  Serial.print(F("INFO,f <0-"));    Serial.print(FAN_PCT_MAX);
  Serial.println(F(">  set shared fan speed percent"));
  Serial.println(F("INFO,o          open flaps and hold"));
  Serial.println(F("INFO,c          close flaps"));
  Serial.print(F("INFO,g <ms>     one gust ("));
  Serial.print(GUST_MIN_MS);  Serial.print('-');  Serial.print(GUST_MAX_MS);
  Serial.println(F(" ms)"));
  Serial.println(F("INFO,s          status"));
  Serial.println(F("INFO,t          this board's time in microseconds"));
  Serial.println(F("INFO,k          keep going (no reply)"));
  Serial.println(F("INFO,w <0|1>    wind sensor readings off / on"));
  Serial.println(F("INFO,x          STOP: flaps closed and fans 0"));
}

void printStatus() {
  Serial.print(F("STATUS,"));
  Serial.print(fanPercent);        Serial.print(',');
  Serial.print(rpm[0]);            Serial.print(',');
  Serial.print(rpm[1]);            Serial.print(',');
  Serial.print(rpm[2]);            Serial.print(',');
  Serial.print(fansSettled() ? 1 : 0); Serial.print(',');
  Serial.print(flapMode == MODE_CLOSED ? F("CLOSED") : F("OPEN"));
  Serial.print(',');
  Serial.println(switchPressed() ? 1 : 0);
}

void cmdFan(const char *args) {
  long pct;
  NumberResult r = parseNumber(args, pct);
  if (r != NUM_OK) { replyNumberError(r); return; }
  if (pct < 0 || pct > FAN_PCT_MAX) { Serial.println(F("ERR,RANGE")); return; }
  setFanPercent((int)pct);
  Serial.print(F("OK,FAN,"));
  Serial.println(fanPercent);
}

void cmdOpen() {
  if (flapMode == MODE_GUST) { Serial.println(F("ERR,BUSY")); return; }
  unsigned long t = commandFlapsOpen();
  flapMode = MODE_HELD_OPEN;
  Serial.print(F("OK,OPEN,"));
  Serial.println(t);
}

void cmdClose() {
  bool wasGust = (flapMode == MODE_GUST);
  unsigned long t = commandFlapsClosed();
  Serial.print(F("OK,CLOSE,"));
  Serial.println(t);
  if (wasGust) printGustSummary(t);      // 'c' ends a running gust early
}

void cmdGust(const char *args) {
  if (flapMode == MODE_GUST) { Serial.println(F("ERR,BUSY")); return; }
  long ms;
  NumberResult r = parseNumber(args, ms);
  if (r != NUM_OK) { replyNumberError(r); return; }
  if (ms < (long)GUST_MIN_MS || ms > (long)GUST_MAX_MS) { Serial.println(F("ERR,RANGE")); return; }
  // A gust must start from closed flaps, otherwise it isn't a gust.
  if (flapMode == MODE_HELD_OPEN) { Serial.println(F("ERR,FLAPS_OPEN")); return; }
  // The switch must read "not open" before we start. If it is already pressed, a
  // flap or the switch is stuck, and the open time we report would be wrong.
  if (switchPressed()) { Serial.println(F("ERR,SWITCH_STUCK")); return; }

  gustId++;
  gustMs = (unsigned int)ms;
  gustHoldUs = (unsigned long)gustMs * US_PER_MS;
  commandFlapsOpen();
  flapMode = MODE_GUST;
  Serial.print(F("OK,GUST,"));
  Serial.print(gustId);
  Serial.print(',');
  Serial.println(gustMs);
}

void cmdWind(const char *args) {
  long on;
  NumberResult r = parseNumber(args, on);
  if (r != NUM_OK) { replyNumberError(r); return; }
  if (on < 0 || on > 1) { Serial.println(F("ERR,RANGE")); return; }
  windOn = (on == 1);
  windCount = 0;
  lastWindUs = micros();
  Serial.print(F("OK,WIND,"));
  Serial.println(windOn ? 1 : 0);
}

void cmdStop() {
  bool wasGust = (flapMode == MODE_GUST);
  unsigned long t = stopEverything();
  Serial.println(F("OK,STOP"));
  if (wasGust) printGustSummary(t);
}

// Handle one complete line (already lower-case, no newline).
void handleLine(char *line) {
  while (*line == ' ') line++;               // skip leading spaces
  if (*line == '\0') return;                 // empty line: ignore

  char cmd = line[0];
  const char *rest = line + 1;
  // Commands are one letter; "help" or "fan" etc. are not accepted.
  if (*rest != '\0' && *rest != ' ') { Serial.println(F("ERR,UNKNOWN_COMMAND")); return; }

  switch (cmd) {
    case 'h': if (onlySpaces(rest)) printHelp();   else Serial.println(F("ERR,UNEXPECTED_VALUE")); break;
    case 's': if (onlySpaces(rest)) printStatus(); else Serial.println(F("ERR,UNEXPECTED_VALUE")); break;
    case 'o': if (onlySpaces(rest)) cmdOpen();     else Serial.println(F("ERR,UNEXPECTED_VALUE")); break;
    case 'c': if (onlySpaces(rest)) cmdClose();    else Serial.println(F("ERR,UNEXPECTED_VALUE")); break;
    case 't':
      if (onlySpaces(rest)) { Serial.print(F("OK,TIME,")); Serial.println(micros()); }
      else Serial.println(F("ERR,UNEXPECTED_VALUE"));
      break;
    case 'k': break;                         // hearing it is enough, see readSerial()
    case 'x': cmdStop(); break;              // always stop, even if extra text was typed
    case 'f': cmdFan(rest);  break;
    case 'g': cmdGust(rest); break;
    case 'w': cmdWind(rest); break;
    default:  Serial.println(F("ERR,UNKNOWN_COMMAND")); break;
  }
}

// Collect characters into a line without ever waiting (non-blocking).
void readSerial() {
  while (Serial.available() > 0) {
    char ch = (char)Serial.read();

    if (ch == '\n' || ch == '\r') {          // end of a line (either ending works)
      lastHeardMs = millis();
      if (lineOverflow) {
        Serial.println(F("ERR,TOO_LONG"));
      } else {
        lineBuffer[lineLength] = '\0';
        handleLine(lineBuffer);
      }
      lineLength = 0;
      lineOverflow = false;
      continue;
    }

    if (ch == '\t') ch = ' ';
    if (ch >= 'A' && ch <= 'Z') ch = ch - 'A' + 'a';   // case-insensitive

    if (lineLength < LINE_BUFFER_SIZE - 1) {
      lineBuffer[lineLength++] = ch;
    } else {
      lineOverflow = true;                   // keep reading until newline, then reject
    }
  }
}

// ===========================================================================
//  Setup and main loop
// ===========================================================================
void setup() {
  // 1. Safe state first: fans off ...
  setupFanPwm();
  setFanPercent(0);

  // 2. ... and flaps closed. Writing the angle BEFORE attach() makes the very
  //    first servo pulse the CLOSED angle (otherwise the library starts at 90,
  //    which is past fully open).
  flapServo.write(SERVO_CLOSED_DEG);
  flapServo.attach(PIN_SERVO);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, LOW);
  flapMode = MODE_CLOSED;

  // 3. Inputs. Tach and switch both pull to GND when active, so use pull-ups.
  pinMode(PIN_SWITCH, INPUT_PULLUP);
  pinMode(PIN_TACH_1, INPUT_PULLUP);
  pinMode(PIN_TACH_2, INPUT_PULLUP);
  pinMode(PIN_TACH_3, INPUT_PULLUP);
  pinMode(PIN_WIND_OUT, INPUT);
  pinMode(PIN_WIND_TMP, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_TACH_1), onTach1, FALLING);
  attachInterrupt(digitalPinToInterrupt(PIN_TACH_2), onTach2, FALLING);
  attachInterrupt(digitalPinToInterrupt(PIN_TACH_3), onTach3, FALLING);
  lastSampleMs = millis();

  // 4. Say hello.
  Serial.begin(SERIAL_BAUD);
  Serial.println(F("INFO,SENTINEL rig_controller v1.3 ready"));
}

void loop() {
  // No delay() anywhere: each of these returns quickly, so 'x' always works.
  readSerial();
  updateFlaps();
  updateQuietStop();
  updateTach();
  updateWind();
}
