#pragma once
// websocket_mod.h — persistent WebSocket client (FEATURE_WEBSOCKET)
//
// Requires: FEATURE_WIFI, WS_HOST in user_config.h
// Optional: WS_PORT (default 80), WS_PATH (default "/ws")
// Libs:     links2004/WebSockets
//
// A single long-lived connection carries every frame. Reconnection uses the
// same 1->30 s backoff as the other modules so a dead endpoint does not turn
// into a reconnect storm.

#include <Arduino.h>

#if defined(FEATURE_WEBSOCKET) && !defined(FEATURE_WIFI)
  #error "websocket_mod.h: FEATURE_WEBSOCKET requires FEATURE_WIFI"
#endif

#if !defined(FEATURE_WEBSOCKET)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <WiFi.h>
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
  #endif

  #include <WebSocketsClient.h>
  #include "wifi_mod.h"

  #ifndef WS_HOST
    #error "websocket_mod.h: WS_HOST is not defined in user_config.h"
  #endif
  #ifndef WS_PORT
    #define WS_PORT 80
  #endif
  #ifndef WS_PATH
    #define WS_PATH "/ws"
  #endif

  namespace websocket_mod {

    inline WebSocketsClient &client() {
      static WebSocketsClient c;
      return c;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline bool &connected() {
      static bool v = false;
      return v;
    }

    inline unsigned long &backoff_ms() {
      static unsigned long v = 1000UL;
      return v;
    }

    inline unsigned long &last_attempt_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline void on_event(WStype_t type, uint8_t *payload, size_t length) {
      switch (type) {
        case WStype_CONNECTED:
          connected() = true;
          backoff_ms() = 1000UL;
          Serial.print(F("[ws] connected to "));
          Serial.println(F(WS_HOST));
          break;
        case WStype_DISCONNECTED:
          connected() = false;
          Serial.println(F("[ws] disconnected"));
          break;
        case WStype_TEXT:
          Serial.print(F("[ws] rx: "));
          Serial.write(payload, length);
          Serial.println();
          break;
        case WStype_ERROR:
          Serial.println(F("[ws] error"));
          break;
        default:
          break;
      }
    }

    inline void connect_once() {
      client().begin(WS_HOST, WS_PORT, WS_PATH);
      client().onEvent(on_event);
      client().setReconnectInterval(500);
      ready() = true;
      last_attempt_ms() = millis();
      Serial.print(F("[ws] connecting to ws://"));
      Serial.print(F(WS_HOST));
      Serial.print(':');
      Serial.print(WS_PORT);
      Serial.println(F(WS_PATH));
    }

    // Call once from setup().
    inline void begin() {
      connect_once();
    }

    // Call from loop(). Drives the client and re-arms after a long outage.
    inline void loop() {
      if (!ready()) return;
      if (!wifi_mod::connected()) {
        if (connected()) {
          client().disconnect();
          connected() = false;
        }
        return;
      }
      client().loop();

      if (!connected()) {
        const unsigned long now = millis();
        if (now - last_attempt_ms() >= backoff_ms()) {
          last_attempt_ms() = now;
          backoff_ms() = (backoff_ms() >= 30000UL) ? 30000UL : (backoff_ms() * 2UL);
          client().disconnect();
          connect_once();
        }
      }
    }

    inline bool send(const String &text) {
      if (!connected()) return false;
      return client().sendTXT(text);
    }

    inline bool send(const char *text) {
      return send(String(text));
    }

  }  // namespace websocket_mod

#endif  // FEATURE_WEBSOCKET
