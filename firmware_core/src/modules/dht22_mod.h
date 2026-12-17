#pragma once
// dht22_mod.h — DHT22 temperature & humidity sensor (FEATURE_DHT22)
//
// Requires: DHT_PIN in user_config.h
// Libs:     adafruit/DHT sensor library, adafruit/Adafruit Unified Sensor
//
// Sampling cadence: 2 s minimum (DHT22 hardware limit), 5 s default.
// Readings are cached so loop() callers never block on the sensor.

#include <Arduino.h>

#if !defined(FEATURE_DHT22)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <DHT.h>

  #ifndef DHT_PIN
    #error "dht22_mod.h: DHT_PIN is not defined in user_config.h"
  #endif
  #ifndef DHT_TYPE
    #define DHT_TYPE DHT22
  #endif
  #ifndef DHT_INTERVAL_MS
    #define DHT_INTERVAL_MS 5000UL
  #endif

  namespace dht22_mod {

    inline DHT &sensor() {
      static DHT d(DHT_PIN, DHT_TYPE);
      return d;
    }

    inline unsigned long &last_read_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline float &last_temp_c() {
      static float v = NAN;
      return v;
    }

    inline float &last_humidity() {
      static float v = NAN;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      sensor().begin();
      Serial.print(F("[dht22] sensor on GPIO"));
      Serial.println(DHT_PIN);
    }

    // Call from loop(). Reads at most once per DHT_INTERVAL_MS; never blocks
    // longer than the sensor conversion (~2 s worst case, usually ~25 ms).
    inline void loop() {
      const unsigned long now = millis();
      if (last_read_ms() != 0 && (now - last_read_ms()) < DHT_INTERVAL_MS) return;
      last_read_ms() = now;

      const float t = sensor().readTemperature();
      const float h = sensor().readHumidity();

      if (isnan(t) || isnan(h)) {
        Serial.println(F("[dht22] read failed (checksum)"));
        return;
      }
      last_temp_c() = t;
      last_humidity() = h;

      Serial.print(F("[dht22] T="));
      Serial.print(t, 1);
      Serial.print(F("C H="));
      Serial.print(h, 1);
      Serial.println(F("%"));
    }

    inline bool valid() {
      return !isnan(last_temp_c()) && !isnan(last_humidity());
    }

    inline float temperature_c() {
      return last_temp_c();
    }

    inline float humidity() {
      return last_humidity();
    }

  }  // namespace dht22_mod

#endif  // FEATURE_DHT22
