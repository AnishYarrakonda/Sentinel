// Pretend servo library for tests on a computer. It only remembers the angle.
#pragma once
struct Servo {
  int angle = 90;
  void write(int degrees);
  void attach(int) {}
};
