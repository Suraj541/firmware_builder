#pragma once
// http_webhook_mod.h — periodic HTTP POST telemetry (FEATURE_HTTP_WEBHOOK)
//
// Requires: FEATURE_WIFI, and WEBHOOK_URL in user_config.h
// Optional: WEBHOOK_INTERVAL_MS (default 60000)
//
// Posts a small JSON body on a fixed interval. The request is fire-and-forget:
// the response is drained and discarded, so a slow or dead endpoint costs one
// TCP timeout at most and never blocks loop() beyond that.

#include <Arduino.h>

#if defined(FEATURE_HTTP_WEBHOOK) && !defined(FEATURE_WIFI)
  #error "http_webhook_mod.h: FEATURE_HTTP_WEBHOOK requires FEATURE_WIFI"
#endif

#if !defined(FEATURE_HTTP_WEBHOOK)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <WiFi.h>
    #include <HTTPClient.h>
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
    #include <ESP8266HTTPClient.h>
  #endif

  #include "wifi_mod.h"

  #ifndef WEBHOOK_URL
    #error "http_webhook_mod.h: WEBHOOK_URL is not defined in user_config.h"
  #endif
  #ifndef WEBHOOK_INTERVAL_MS
    #define WEBHOOK_INTERVAL_MS 60000UL
  #endif

  namespace http_webhook_mod {

    inline unsigned long &last_post_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline uint32_t &sent_count() {
      static uint32_t v = 0;
      return v;
    }

    inline uint32_t &fail_count() {
      static uint32_t v = 0;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      Serial.print(F("[webhook] target "));
      Serial.println(F(WEBHOOK_URL));
    }

    // Call from loop(). Never blocks longer than the HTTP timeout.
    inline void loop() {
      if (!wifi_mod::connected()) return;
      const unsigned long now = millis();
      if (last_post_ms() != 0 && (now - last_post_ms()) < WEBHOOK_INTERVAL_MS) return;
      last_post_ms() = now;

      char body[128];
      snprintf(body, sizeof(body),
               "{\"uptime_s\":%lu,\"rssi\":%ld,\"ip\":\"%s\"}",
               static_cast<unsigned long>(now / 1000UL),
               static_cast<long>(wifi_mod::rssi()),
               wifi_mod::ip().c_str());

      #if defined(ESP32)
        WiFiClient client;
        HTTPClient http;
      #else
        WiFiClient client;
        HTTPClient http;
      #endif

      if (!http.begin(client, WEBHOOK_URL)) {
        ++fail_count();
        return;
      }
      http.addHeader("Content-Type", "application/json");
      const int code = http.POST(reinterpret_cast<uint8_t *>(body), strlen(body));
      http.end();

      if (code >= 200 && code < 300) {
        ++sent_count();
      } else {
        ++fail_count();
        Serial.print(F("[webhook] POST failed, code="));
        Serial.println(code);
      }
    }

    inline bool post_now() {
      last_post_ms() = 0;
      loop();
      return fail_count() == 0;
    }

  }  // namespace http_webhook_mod

#endif  // FEATURE_HTTP_WEBHOOK
