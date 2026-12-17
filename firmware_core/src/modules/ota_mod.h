#pragma once
// ota_mod.h — ArduinoOTA network firmware updates (FEATURE_OTA)
//
// Requires: FEATURE_WIFI, and OTA_HOSTNAME / OTA_PASSWORD in user_config.h
// Partition: MUST use a dual-slot table (min_spiffs.csv). huge_app.csv has no
//            app1/otadata and ArduinoOTA will fail to update.
//
// Requires: FEATURE_WIFI
// Optional: OTA_PORT (default 3232)

#include <Arduino.h>

#if defined(FEATURE_OTA) && !defined(FEATURE_WIFI)
  #error "ota_mod.h: FEATURE_OTA requires FEATURE_WIFI"
#endif

#if !defined(FEATURE_OTA)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <ArduinoOTA.h>
  #include "wifi_mod.h"

  #ifndef OTA_HOSTNAME
    #error "ota_mod.h: OTA_HOSTNAME is not defined in user_config.h"
  #endif
  #ifndef OTA_PASSWORD
    #error "ota_mod.h: OTA_PASSWORD is not defined in user_config.h"
  #endif
  #ifndef OTA_PORT
    #define OTA_PORT 3232
  #endif

  namespace ota_mod {

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline bool &reboot_pending() {
      static bool v = false;
      return v;
    }

    // Call once from setup(), after wifi_mod::begin().
    inline void begin() {
      ArduinoOTA.setPort(OTA_PORT);
      ArduinoOTA.setHostname(OTA_HOSTNAME);
      ArduinoOTA.setPassword(OTA_PASSWORD);

      ArduinoOTA.onStart([]() {
        const String type =
            (ArduinoOTA.getCommand() == U_FLASH) ? F("firmware") : F("filesystem");
        Serial.print(F("[ota] update start: "));
        Serial.println(type);
      });

      ArduinoOTA.onEnd([]() {
        Serial.println(F("\n[ota] update complete, rebooting"));
      });

      ArduinoOTA.onProgress([](unsigned int progress, unsigned int total) {
        // 10% tick marks keep the serial log readable.
        if (total == 0) return;
        const unsigned int pct = (progress * 100U) / total;
        static unsigned int last_pct = 101U;
        if (pct / 10U != last_pct / 10U) {
          last_pct = pct;
          Serial.print(F("[ota] "));
          Serial.print(pct);
          Serial.println('%');
        }
      });

      ArduinoOTA.onError([](ota_error_t error) {
        Serial.print(F("[ota] error["));
        Serial.print(static_cast<int>(error));
        Serial.print(F("]: "));
        switch (error) {
          case OTA_AUTH_ERROR:    Serial.println(F("auth failed"));      break;
          case OTA_BEGIN_ERROR:   Serial.println(F("begin failed"));     break;
          case OTA_CONNECT_ERROR: Serial.println(F("connect failed"));   break;
          case OTA_RECEIVE_ERROR: Serial.println(F("receive failed"));   break;
          case OTA_END_ERROR:     Serial.println(F("end failed"));       break;
          default:                Serial.println(F("unknown"));          break;
        }
      });

      ArduinoOTA.begin();
      ready() = true;
      Serial.print(F("[ota] listening as "));
      Serial.print(F(OTA_HOSTNAME));
      Serial.print(':');
      Serial.println(OTA_PORT);
    }

    // Call from loop(). Handles inbound update requests; no-op while Wi-Fi is
    // down and before begin() has run.
    inline void loop() {
      if (!ready()) return;
      if (!wifi_mod::connected()) return;
      ArduinoOTA.handle();
    }

  }  // namespace ota_mod

#endif  // FEATURE_OTA
