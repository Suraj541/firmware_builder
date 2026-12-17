#pragma once
// esp_now_mod.h — ESP-NOW peer transport (FEATURE_ESP_NOW)
//
// Optional: ESP_NOW_CHANNEL (1..13, default 1)
//           ESP_NOW_PEER_MAC ({0xAA,...} brace init, default broadcast)
//
// ESP32 only. ESP8266 has an ESP-NOW API but it is a different library with a
// different signature, so this module is a compile-time error there rather
// than pretending one implementation covers both.
//
// Arduino-ESP32 4.x replaced the raw esp_now_* C calls with the ESP_NOW class
// in <ESP32_NOW.h>. This module targets that API; on a 2.x/3.x core the
// #include fails loudly, which is the correct signal that the platform needs
// upgrading rather than a silently mis-compiled driver.
//
// The radio is brought up in STA mode without associating to an AP, so ESP-NOW
// works standalone or alongside FEATURE_WIFI.

#include <Arduino.h>

#if defined(FEATURE_ESP_NOW) && defined(ESP8266)
  #error "esp_now_mod.h: ESP-NOW is not supported on ESP8266 in this firmware"
#endif

#if !defined(FEATURE_ESP_NOW)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <Network.h>
  #include <WiFi.h>
  #include <ESP32_NOW.h>

  #ifndef ESP_NOW_CHANNEL
    #define ESP_NOW_CHANNEL 1
  #endif

  namespace esp_now_mod {

    // A peer that simply logs what it receives. The base class owns the
    // receive callback, so no global function pointer is needed.
    class LoggingPeer : public ESP_NOW_Peer {
     public:
      LoggingPeer(const uint8_t *mac, uint8_t channel)
          : ESP_NOW_Peer(mac, channel, WIFI_IF_STA, nullptr) {}

      bool begin() {
        if (!add()) return false;
        Serial.print(F("[espnow] peer "));
        Serial.println(ESP_NOW_Peer::mac().toString().c_str());
        return true;
      }

      void onReceive(const uint8_t *data, size_t len, bool broadcast) override {
        (void)broadcast;
        Serial.print(F("[espnow] rx "));
        Serial.print(static_cast<unsigned>(len));
        Serial.print(F("B: "));
        Serial.write(data, len);
        Serial.println();
      }

      void onSent(bool success) override {
        if (!success) Serial.println(F("[espnow] send failed"));
      }
    };

    inline uint8_t *broadcast_mac() {
      static uint8_t mac[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
      return mac;
    }

    inline uint8_t *peer_mac() {
      #ifdef ESP_NOW_PEER_MAC
        static uint8_t mac[6] = ESP_NOW_PEER_MAC;
      #else
        static uint8_t mac[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
      #endif
      return mac;
    }

    inline LoggingPeer &peer() {
      static LoggingPeer p(peer_mac(), ESP_NOW_CHANNEL);
      return p;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      WiFi.mode(WIFI_STA);
      WiFi.disconnect();  // radio up, no association

      if (!ESP_NOW.begin()) {
        Serial.println(F("[espnow] init failed"));
        return;
      }
      if (!peer().begin()) {
        Serial.println(F("[espnow] peer add failed"));
        return;
      }
      ready() = true;
      Serial.print(F("[espnow] channel "));
      Serial.println(ESP_NOW_CHANNEL);
    }

    // Call from loop(). The stack delivers onReceive() asynchronously.
    inline void loop() {}

    // Send to the configured peer. Returns false when not ready or too large.
    inline bool send(const uint8_t *data, size_t len) {
      if (!ready()) return false;
      if (static_cast<int>(len) > ESP_NOW.getMaxDataLen()) return false;
      return peer().send(data, len);
    }

    inline bool send(const char *text) {
      return send(reinterpret_cast<const uint8_t *>(text), strlen(text));
    }

  }  // namespace esp_now_mod

#endif  // FEATURE_ESP_NOW
