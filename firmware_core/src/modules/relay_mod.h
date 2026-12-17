#pragma once
// relay_mod.h — Relay output switch (FEATURE_RELAY)
//
// Requires: RELAY_PIN in user_config.h
// Optional: RELAY_ACTIVE_LOW (define to invert logic for active-low boards)
//           RELAY_DEFAULT_ON   (define to energise on boot)
//
// The pin is driven once at setup() and thereafter only on explicit set().
// No polling, no timers — the GPIO holds its latch state.

#include <Arduino.h>

#if !defined(FEATURE_RELAY)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #ifndef RELAY_PIN
    #error "relay_mod.h: RELAY_PIN is not defined in user_config.h"
  #endif

  namespace relay_mod {

    inline bool &state() {
      static bool v = false;
      return v;
    }

    inline uint8_t on_level() {
      #ifdef RELAY_ACTIVE_LOW
        return LOW;
      #else
        return HIGH;
      #endif
    }

    inline uint8_t off_level() {
      return (on_level() == HIGH) ? LOW : HIGH;
    }

    inline void write(bool on) {
      digitalWrite(RELAY_PIN, on ? on_level() : off_level());
      state() = on;
    }

    // Call once from setup().
    inline void begin() {
      // Pre-load the latch level *before* switching the pin to OUTPUT so the
      // relay never glitches on during boot.
      digitalWrite(RELAY_PIN, off_level());
      pinMode(RELAY_PIN, OUTPUT);
      #ifdef RELAY_DEFAULT_ON
        write(true);
      #else
        write(false);
      #endif
      Serial.print(F("[relay] GPIO"));
      Serial.print(RELAY_PIN);
      Serial.print(F(" -> "));
      Serial.println(state() ? F("ON") : F("OFF"));
    }

    // Call from loop(). Kept for interface symmetry; no work to do.
    inline void loop() {}

    inline void on()  { write(true); }
    inline void off() { write(false); }
    inline void toggle() { write(!state()); }
    inline bool is_on() { return state(); }

  }  // namespace relay_mod

#endif  // FEATURE_RELAY
