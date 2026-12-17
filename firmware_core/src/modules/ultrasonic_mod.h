#pragma once
// ultrasonic_mod.h — HC-SR04 ultrasonic distance (FEATURE_ULTRASONIC)
//
// Requires: ULTRASONIC_TRIG_PIN, ULTRASONIC_ECHO_PIN in user_config.h
// Optional: ULTRASONIC_MAX_CM (default 400), ULTRASONIC_INTERVAL_MS (60000)
//
// pulseIn() is used with an explicit timeout so a missing echo returns 0
// instead of hanging forever. The 400 cm ceiling is the sensor's own limit;
// anything beyond it is reported as invalid rather than as a huge distance.
//
// ECHO is a 5 V output. On a 3.3 V-only board it needs a divider — the driver
// cannot detect that, so it is documented here and in the catalog notes.

#include <Arduino.h>

#if !defined(FEATURE_ULTRASONIC)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #ifndef ULTRASONIC_TRIG_PIN
    #error "ultrasonic_mod.h: ULTRASONIC_TRIG_PIN is not defined in user_config.h"
  #endif
  #ifndef ULTRASONIC_ECHO_PIN
    #error "ultrasonic_mod.h: ULTRASONIC_ECHO_PIN is not defined in user_config.h"
  #endif
  #ifndef ULTRASONIC_MAX_CM
    #define ULTRASONIC_MAX_CM 400
  #endif
  #ifndef ULTRASONIC_INTERVAL_MS
    #define ULTRASONIC_INTERVAL_MS 60000UL
  #endif

  namespace ultrasonic_mod {

    // Speed of sound at 20 C: 343 m/s = 29.1 us per cm of round trip.
    inline const float kUsPerCm = 58.0f;

    inline unsigned long &last_read_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline float &last_cm() {
      static float v = NAN;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      pinMode(ULTRASONIC_TRIG_PIN, OUTPUT);
      digitalWrite(ULTRASONIC_TRIG_PIN, LOW);
      pinMode(ULTRASONIC_ECHO_PIN, INPUT);
      Serial.print(F("[ultrasonic] trig=GPIO"));
      Serial.print(ULTRASONIC_TRIG_PIN);
      Serial.print(F(" echo=GPIO"));
      Serial.println(ULTRASONIC_ECHO_PIN);
    }

    // One measurement. Returns NAN on timeout or out-of-range.
    inline float measure() {
      digitalWrite(ULTRASONIC_TRIG_PIN, LOW);
      delayMicroseconds(2);
      digitalWrite(ULTRASONIC_TRIG_PIN, HIGH);
      delayMicroseconds(10);
      digitalWrite(ULTRASONIC_TRIG_PIN, LOW);

      // Timeout is 2x the round trip for the maximum range, so a valid echo at
      // the edge of range is not truncated.
      const unsigned long timeout_us =
          static_cast<unsigned long>(ULTRASONIC_MAX_CM) * kUsPerCm * 2UL;

      const unsigned long duration = pulseIn(ULTRASONIC_ECHO_PIN, HIGH, timeout_us);
      if (duration == 0) return NAN;

      const float cm = static_cast<float>(duration) / kUsPerCm;
      if (cm <= 0.0f || cm > static_cast<float>(ULTRASONIC_MAX_CM)) return NAN;
      return cm;
    }

    // Call from loop().
    inline void loop() {
      const unsigned long now = millis();
      if (last_read_ms() != 0 && (now - last_read_ms()) < ULTRASONIC_INTERVAL_MS) return;
      last_read_ms() = now;

      const float cm = measure();
      if (isnan(cm)) {
        Serial.println(F("[ultrasonic] no echo"));
        return;
      }
      last_cm() = cm;
      Serial.print(F("[ultrasonic] "));
      Serial.print(cm, 1);
      Serial.println(F(" cm"));
    }

    inline bool valid() {
      return !isnan(last_cm());
    }

    inline float distance_cm() {
      return last_cm();
    }

  }  // namespace ultrasonic_mod

#endif  // FEATURE_ULTRASONIC
