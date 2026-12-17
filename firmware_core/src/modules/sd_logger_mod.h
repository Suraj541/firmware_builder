#pragma once
// sd_logger_mod.h — CSV telemetry to an SD card (FEATURE_SD_LOGGER)
//
// Requires: SD_CS_PIN in user_config.h
// Optional: SD_SCK_PIN, SD_MISO_PIN, SD_MOSI_PIN, SD_LOG_INTERVAL_MS (60000)
//
// Appends one CSV row per interval. The file is opened and closed per write so
// the card is never left in a dirty state if power is cut between samples —
// wear levelling on a cheap card matters less than a corrupt filesystem.
//
// If the card fails to mount the module disables itself and logs once, rather
// than retrying every loop and blocking the rest of the firmware.

#include <Arduino.h>

#if !defined(FEATURE_SD_LOGGER)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <SPI.h>
  #include <SD.h>

  #ifndef SD_CS_PIN
    #error "sd_logger_mod.h: SD_CS_PIN is not defined in user_config.h"
  #endif
  #ifndef SD_LOG_INTERVAL_MS
    #define SD_LOG_INTERVAL_MS 60000UL
  #endif
  #ifndef SD_LOG_FILE
    #define SD_LOG_FILE "/telemetry.csv"
  #endif

  // Self-contained: pull in the telemetry source this module may reference.
  #ifdef FEATURE_DHT22
    #include "dht22_mod.h"
  #endif

  namespace sd_logger_mod {

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline bool &failed() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_write_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline uint32_t &rows_written() {
      static uint32_t v = 0;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      #if defined(SD_SCK_PIN) && defined(SD_MISO_PIN) && defined(SD_MOSI_PIN)
        SPI.begin(SD_SCK_PIN, SD_MISO_PIN, SD_MOSI_PIN, SD_CS_PIN);
      #else
        SPI.begin();
      #endif

      if (!SD.begin(SD_CS_PIN)) {
        failed() = true;
        Serial.println(F("[sd] mount failed; logging disabled"));
        return;
      }

      // Write a header only when the file is new, so restarts do not stack
      // headers on top of existing data.
      if (!SD.exists(SD_LOG_FILE)) {
        File f = SD.open(SD_LOG_FILE, FILE_WRITE);
        if (f) {
          f.println(F("uptime_s,temp_c,humidity_pct"));
          f.close();
        }
      }
      ready() = true;
      Serial.print(F("[sd] logging to "));
      Serial.println(F(SD_LOG_FILE));
    }

    // Call from loop().
    inline void loop() {
      if (!ready()) return;
      const unsigned long now = millis();
      if (last_write_ms() != 0 && (now - last_write_ms()) < SD_LOG_INTERVAL_MS) return;
      last_write_ms() = now;

      char row[96];
      float t = NAN;
      float h = NAN;
      #ifdef FEATURE_DHT22
        t = dht22_mod::temperature_c();
        h = dht22_mod::humidity();
      #endif
      snprintf(row, sizeof(row), "%lu,%.1f,%.1f",
               static_cast<unsigned long>(now / 1000UL),
               static_cast<double>(t), static_cast<double>(h));

      File f = SD.open(SD_LOG_FILE, FILE_APPEND);
      if (!f) {
        Serial.println(F("[sd] append failed"));
        return;
      }
      f.println(row);
      f.close();
      ++rows_written();
    }

    inline uint32_t rows() {
      return rows_written();
    }

    inline bool mounted() {
      return ready();
    }

  }  // namespace sd_logger_mod

#endif  // FEATURE_SD_LOGGER
