// The warning app. See ../README.md.
#pragma once

#include <stdint.h>

#define WARNING_BYTES 24   // the size of the message in shared/warning.py

// For the wind estimate on the scout: call this once when it feels a gust.
// warning is 24 bytes, packed like shared/warning.py. It can't block.
void warningSendOwn(const uint8_t *warning);
