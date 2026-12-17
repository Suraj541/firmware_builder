#pragma once
// mqtt_mod.h — MQTT telemetry client (FEATURE_MQTT)
//
// Thin non-blocking wrapper over PubSubClient with reconnect backoff.
// Requires: FEATURE_WIFI, and MQTT_BROKER / MQTT_TOPIC / MQTT_CLIENT_ID
//           in user_config.h
//
// PubSubClient default packet buffer is 256 B; raised to 512 B for payloads.

#include <Arduino.h>

#if defined(FEATURE_MQTT) && !defined(FEATURE_WIFI)
  #error "mqtt_mod.h: FEATURE_MQTT requires FEATURE_WIFI"
#endif

#if !defined(FEATURE_MQTT)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <PubSubClient.h>
  #include "wifi_mod.h"

  #ifndef MQTT_BROKER
    #error "mqtt_mod.h: MQTT_BROKER is not defined in user_config.h"
  #endif
  #ifndef MQTT_TOPIC
    #error "mqtt_mod.h: MQTT_TOPIC is not defined in user_config.h"
  #endif
  #ifndef MQTT_PORT
    #define MQTT_PORT 1883
  #endif
  #ifndef MQTT_CLIENT_ID
    #define MQTT_CLIENT_ID "esp-generic-device"
  #endif

  namespace mqtt_mod {

    inline WiFiClient &net_client() {
      static WiFiClient c;
      return c;
    }

    inline PubSubClient &client() {
      static PubSubClient c(net_client());
      static bool configured = false;
      if (!configured) {
        c.setServer(MQTT_BROKER, MQTT_PORT);
        c.setBufferSize(512);
        configured = true;
      }
      return c;
    }

    inline unsigned long &backoff_ms() {
      static unsigned long v = 1000UL;
      return v;
    }

    inline unsigned long &last_attempt_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline bool connected() {
      return client().connected();
    }

    // Call once from setup().
    inline void begin() {
      client();  // force configuration
      Serial.print(F("[mqtt] broker "));
      Serial.print(F(MQTT_BROKER));
      Serial.print(':');
      Serial.println(MQTT_PORT);
    }

    // Call from loop(). Never blocks; reconnects with backoff once Wi-Fi is up.
    inline void loop() {
      if (wifi_mod::connected()) {
        if (!client().connected()) {
          const unsigned long now = millis();
          if (now - last_attempt_ms() >= backoff_ms()) {
            last_attempt_ms() = now;
            Serial.print(F("[mqtt] connecting as "));
            Serial.println(F(MQTT_CLIENT_ID));
            if (client().connect(MQTT_CLIENT_ID)) {
              Serial.println(F("[mqtt] connected"));
              backoff_ms() = 1000UL;
            } else {
              Serial.print(F("[mqtt] failed, state="));
              Serial.println(client().state());
              backoff_ms() = (backoff_ms() >= 30000UL) ? 30000UL : (backoff_ms() * 2UL);
            }
          }
        }
      }
      client().loop();  // always service keepalive / inbound
    }

    // Publish a payload; returns false when not connected (call is a no-op).
    inline bool publish(const char *payload, bool retained = false) {
      if (!connected()) return false;
      return client().publish(MQTT_TOPIC, payload, retained);
    }

    inline bool publish(const String &payload, bool retained = false) {
      return publish(payload.c_str(), retained);
    }

  }  // namespace mqtt_mod

#endif  // FEATURE_MQTT
