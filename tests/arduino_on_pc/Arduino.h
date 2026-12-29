// A pretend Arduino, so the REAL rig_controller.ino can run on a computer.
// It is for tests only. Time is pretend too: it moves when the test says so.
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>

// On the Arduino a long is 4 bytes, on a computer it is 8. Make it 4 here too,
// or the clock that goes back to zero after 71.6 minutes would act differently.
#define long int

#define F(text) text
#define _BV(bit) (1 << (bit))
enum { LOW, HIGH, INPUT, OUTPUT, INPUT_PULLUP, FALLING };
enum { COM1A1 = 7, WGM11 = 1, WGM13 = 4, CS10 = 0 };
extern uint16_t TCCR1A, TCCR1B, TCNT1, ICR1, OCR1A;

unsigned long micros();
unsigned long millis();
int digitalRead(int pin);
enum { A0 = 54, A1 = 55 };
int analogRead(int pin);
void pinMode(int pin, int mode);
inline void digitalWrite(int, int) {}
inline int digitalPinToInterrupt(int pin) { return pin; }
inline void attachInterrupt(int, void (*)(), int) {}
inline void noInterrupts() {}
inline void interrupts() {}

struct PretendSerial {
  std::deque<char> in;
  void begin(unsigned long) {}
  int room = 63;                          // free space for sending. The real one has 63
  int availableForWrite() { return room; }
  int available() { return (int)in.size(); }
  int read() { char c = in.front(); in.pop_front(); return c; }
  void print(const char *text) { fputs(text, stdout); }
  void print(char c) { putchar(c); }
  void print(int n) { printf("%d", n); }
  void print(unsigned int n) { printf("%u", n); }
  template <class T> void println(T value) { print(value); putchar('\n'); }
};
extern PretendSerial Serial;
