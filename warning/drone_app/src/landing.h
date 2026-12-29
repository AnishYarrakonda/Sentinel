// Lands the drone by itself when it stops hearing the computer. See ../README.md.
#pragma once

#include <stddef.h>
#include <stdint.h>

// A message from the computer that starts with 'L': "I'm still here".
void landingHear(const uint8_t *data, size_t length);

// Call this about once a millisecond.
void landingStep(void);
