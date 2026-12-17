#pragma once
// deep_sleep_mod.h — timed / pin-wake deep sleep (FEATURE_DEEP_SLEEP)
//
// Optional: DEEP_SLEEP_SECONDS (default 60), DEEP_SLEEP_WAKE_PIN
//
// The device samples, then sleeps for DEEP_SLEEP_SECONDS and reboots. Because
// ESP32/ESP8266 deep sleep restarts from setup(), the module exposes a
// wake-reason helper so the application can tell a cold boot from a timer
// wake and skip one-time work.
//
// ESP8266 has no pin wake source; only the timer is used there and
// DEEP_SLEEP_WAKE_PIN is ignored with a warning at compile time.

#include <Arduino.h>

#if !defined(FEATURE_DEEP_SLEEP)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <esp_sleep.h>
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
  #endif

  #ifndef DEEP_SLEEP_SECONDS
    #define DEEP_SLEEP_SECONDS 60
  #endif

  #if defined(ESP8266) && defined(DEEP_SLEEP_WAKE_PIN)
    #warning "deep_sleep_mod.h: ESP8266 has no pin wake; DEEP_SLEEP_WAKE_PIN ignored"
  #endif

  namespace deep_sleep_mod {

    enum WakeReason {
      WAKE_COLD = 0,
      WAKE_TIMER,
      WAKE_PIN,
      WAKE_UNKNOWN,
    };

    inline WakeReason &reason() {
      static WakeReason v = WAKE_UNKNOWN;
      return v;
    }

    // Call first thing in setup(), before anything that would reset the reason.
    inline void capture_wake_reason() {
      #if defined(ESP32)
        // esp_sleep_get_wakeup_cause() is deprecated in IDF 5.x in favour of
        // esp_sleep_get_wakeup_causes(), which reports every source that fired.
        // WakeReason is a single value, so the highest-priority source wins.
        const uint32_t causes = esp_sleep_get_wakeup_causes();
        if (causes & (1UL << ESP_SLEEP_WAKEUP_TIMER)) {
          reason() = WAKE_TIMER;
        } else if (causes & ((1UL << ESP_SLEEP_WAKEUP_EXT0) |
                             (1UL << ESP_SLEEP_WAKEUP_EXT1) |
                             (1UL << ESP_SLEEP_WAKEUP_GPIO))) {
          reason() = WAKE_PIN;
        } else if (causes == 0) {
          reason() = WAKE_COLD;
        } else {
          reason() = WAKE_UNKNOWN;
        }
      #elif defined(ESP8266)
        const rst_info *info = ESP.getResetInfoPtr();
        reason() = (info && info->reason == REASON_DEEP_SLEEP_AWAKE)
                       ? WAKE_TIMER
                       : WAKE_COLD;
      #endif

      Serial.print(F("[sleep] wake reason "));
      Serial.println(static_cast<int>(reason()));
    }

    // Call once from setup(). Arms the wake sources; does NOT sleep.
    inline void begin() {
      #if defined(ESP32)
        #ifdef DEEP_SLEEP_WAKE_PIN
          // EXT0 wakes on a single pin level. HIGH means "button to 3V3";
          // change to ESP_EXT0_WAKEUP_LEVEL_LOW for a switch to GND.
          esp_sleep_enable_ext0_wakeup(
              static_cast<gpio_num_t>(DEEP_SLEEP_WAKE_PIN), 1);
        #endif
        esp_sleep_enable_timer_wakeup(
            static_cast<uint64_t>(DEEP_SLEEP_SECONDS) * 1000000ULL);
      #elif defined(ESP8266)
        // ESP8266 timer wake is configured at the moment of sleeping.
      #endif
      Serial.print(F("[sleep] armed for "));
      Serial.print(DEEP_SLEEP_SECONDS);
      Serial.println(F(" s"));
    }

    // Call from loop() when the work for this cycle is done.
    inline void sleep_now() {
      Serial.println(F("[sleep] entering deep sleep"));
      Serial.flush();
      #if defined(ESP32)
        esp_deep_sleep_start();
      #elif defined(ESP8266)
        ESP.deepSleep(static_cast<uint64_t>(DEEP_SLEEP_SECONDS) * 1000000ULL);
      #endif
    }

    // No per-iteration work; the device sleeps before loop() matters.
    inline void loop() {}

    inline bool woke_from_timer() {
      return reason() == WAKE_TIMER;
    }

  }  // namespace deep_sleep_mod

#endif  // FEATURE_DEEP_SLEEP
