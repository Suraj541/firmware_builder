#pragma once
// servo_mod.h — angle-controlled servo (FEATURE_SERVO)
//
// Requires: SERVO_PIN in user_config.h
// Optional: SERVO_MIN_US (500), SERVO_MAX_US (2500), SERVO_DEFAULT_DEG (90)
//
// Library selection differs by platform:
//   ESP32   -- ESP32Servo (bundled Servo.h is not present on all cores)
//   ESP8266 -- Servo.h ships with the core
// If neither header is available the build fails with a clear message instead
// of producing firmware that silently never moves the servo.

#include <Arduino.h>

#if !defined(FEATURE_SERVO)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #if __has_include(<ESP32Servo.h>)
      #include <ESP32Servo.h>
    #else
      #error "servo_mod.h: ESP32Servo.h not found; add esp32servo to lib_deps"
    #endif
  #elif defined(ESP8266)
    #include <Servo.h>
  #else
    #error "servo_mod.h: unsupported target"
  #endif

  #ifndef SERVO_PIN
    #error "servo_mod.h: SERVO_PIN is not defined in user_config.h"
  #endif
  #ifndef SERVO_MIN_US
    #define SERVO_MIN_US 500
  #endif
  #ifndef SERVO_MAX_US
    #define SERVO_MAX_US 2500
  #endif
  #ifndef SERVO_DEFAULT_DEG
    #define SERVO_DEFAULT_DEG 90
  #endif

  namespace servo_mod {

    inline Servo &servo() {
      static Servo s;
      return s;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline int &angle_deg() {
      static int v = SERVO_DEFAULT_DEG;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      servo().attach(SERVO_PIN, SERVO_MIN_US, SERVO_MAX_US);
      ready() = true;
      set_angle(SERVO_DEFAULT_DEG);
      Serial.print(F("[servo] GPIO"));
      Serial.print(SERVO_PIN);
      Serial.print(F(" us "));
      Serial.print(SERVO_MIN_US);
      Serial.print('-');
      Serial.println(SERVO_MAX_US);
    }

    // Call from loop(). The servo holds its position; nothing to poll.
    inline void loop() {}

    // Named set_angle rather than write(): a free write(int) inside this
    // namespace would be found ahead of ::write(int, const void*, size_t) from
    // unistd.h and break any TU that also pulls in Arduino.h.
    inline void set_angle(int deg) {
      if (!ready()) return;
      if (deg < 0) deg = 0;
      if (deg > 180) deg = 180;
      angle_deg() = deg;
      servo().write(deg);
    }

    inline int angle() {
      return angle_deg();
    }

    inline void detach() {
      if (!ready()) return;
      servo().detach();
      ready() = false;
    }

  }  // namespace servo_mod

#endif  // FEATURE_SERVO
