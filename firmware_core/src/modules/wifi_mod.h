#pragma once
// wifi_mod.h — Wi-Fi Station manager (FEATURE_WIFI)
//
// Non-blocking connect supervisor with exponential-ish backoff.
// Requires: WIFI_SSID, WIFI_PASS in user_config.h
//
// ESP32  -> <WiFi.h>
// ESP8266 -> <ESP8266WiFi.h>

#include <Arduino.h>

#if !defined(FEATURE_WIFI)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <Network.h>
    #include <WiFi.h>
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
  #else
    #error "wifi_mod.h: unsupported target (expected ESP32 or ESP8266)"
  #endif

  #ifndef WIFI_SSID
    #error "wifi_mod.h: WIFI_SSID is not defined in user_config.h"
  #endif
  #ifndef WIFI_PASS
    #error "wifi_mod.h: WIFI_PASS is not defined in user_config.h"
  #endif

  namespace wifi_mod {

    // Retry backoff: 1 s, 2 s, 4 s, capped at 30 s.
    inline unsigned long &backoff_ms() {
      static unsigned long v = 1000UL;
      return v;
    }

    inline unsigned long &last_attempt_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline bool &started() {
      static bool v = false;
      return v;
    }

    inline bool connected() {
      return WiFi.status() == WL_CONNECTED;
    }

    // Call once from setup(). Starts the first association attempt.
    inline void begin() {
      WiFi.mode(WIFI_STA);
      WiFi.setAutoReconnect(true);
      #if defined(ESP8266)
        WiFi.setSleepMode(WIFI_NONE_SLEEP);
      #endif
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      started() = true;
      last_attempt_ms() = millis();
      Serial.print(F("[wifi] connecting to "));
      Serial.println(F(WIFI_SSID));
    }

    // Call from loop(). Never blocks; re-associates with backoff.
    inline void loop() {
      if (!started()) return;
      if (connected()) {
        backoff_ms() = 1000UL;   // reset backoff on success
        return;
      }
      const unsigned long now = millis();
      if (now - last_attempt_ms() < backoff_ms()) return;

      last_attempt_ms() = now;
      Serial.println(F("[wifi] reconnecting..."));
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);

      backoff_ms() = (backoff_ms() >= 30000UL) ? 30000UL : (backoff_ms() * 2UL);
    }

    // Local IP as a String ("0.0.0.0" when down).
    inline String ip() {
      return connected() ? WiFi.localIP().toString() : String(F("0.0.0.0"));
    }

    inline int32_t rssi() {
      return connected() ? static_cast<int32_t>(WiFi.RSSI()) : 0;
    }

  }  // namespace wifi_mod

#endif  // FEATURE_WIFI
