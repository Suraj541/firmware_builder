#pragma once
// espnow_lora_mod.h -- Peer-to-peer ESP-NOW mesh & SX1262/SX1276 LoRa (RadioLib)
//
// Activates:
//   - FEATURE_ESPNOW_MESH : ESP-NOW telemetry broadcaster/receiver (<ESP32_NOW.h>)
//   - FEATURE_LORA_RADIO  : Sub-GHz LoRa transceiver via RadioLib v8.x (SX1262 default, SX1276 optional)

#include <Arduino.h>
#include "device_state.h"

#if defined(FEATURE_ESPNOW_MESH) && defined(ESP8266)
  #error "espnow_lora_mod.h: FEATURE_ESPNOW_MESH requires an ESP32 MCU"
#endif

// ========================================================================= //
// Part 1: Peer-to-peer ESP-NOW telemetry mesh (FEATURE_ESPNOW_MESH)
// ========================================================================= //
#if defined(FEATURE_ESPNOW_MESH)

  #include <Network.h>
  #include <WiFi.h>
  #include <ESP32_NOW.h>
  #include <stdio.h>

  #ifndef ESPNOW_MESH_CHANNEL
    #define ESPNOW_MESH_CHANNEL 1
  #endif
  #ifndef ESPNOW_MESH_INTERVAL_MS
    #define ESPNOW_MESH_INTERVAL_MS 10000UL
  #endif

  namespace espnow_mesh_mod {

    class TelemetryPeer : public ESP_NOW_Peer {
     public:
      TelemetryPeer(const uint8_t *mac, uint8_t channel)
          : ESP_NOW_Peer(mac, channel, WIFI_IF_STA, nullptr) {}

      bool init_peer() {
        return add();
      }

      bool send_bytes(const uint8_t *data, size_t len) {
        return send(data, static_cast<int>(len)) == len;
      }

      void onReceive(const uint8_t *data, size_t len, bool broadcast) override {
        (void)broadcast;
        device_state::DeviceState &st = device_state::state();
        st.espnow_rx_count++;
        device_state::set_status_rgb(0, 96, 64);
        Serial.print(F("[mesh] espnow rx "));
        Serial.print(static_cast<unsigned>(len));
        Serial.print(F("B: "));
        Serial.write(data, len);
        Serial.println();
      }

      void onSent(bool success) override {
        if (!success) {
          Serial.println(F("[mesh] espnow tx failed"));
        }
      }
    };

    inline uint8_t *target_mac() {
  #ifdef ESPNOW_MESH_PEER_MAC
      static uint8_t mac[6] = ESPNOW_MESH_PEER_MAC;
  #else
      static uint8_t mac[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
  #endif
      return mac;
    }

    inline TelemetryPeer &peer() {
      static TelemetryPeer p(target_mac(), ESPNOW_MESH_CHANNEL);
      return p;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_tx_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline uint32_t &tx_seq() {
      static uint32_t v = 0;
      return v;
    }

    inline void begin() {
  #if !defined(FEATURE_WIFI)
      WiFi.mode(WIFI_STA);
      WiFi.disconnect();
  #else
      WiFi.enableSTA(true);
  #endif
      if (!ESP_NOW.begin()) {
        Serial.println(F("[mesh] ESP-NOW init failed"));
        return;
      }
      if (!peer().init_peer()) {
        Serial.println(F("[mesh] peer registration skipped/failed"));
      }
      ready() = true;
      last_tx_ms() = millis();
      Serial.print(F("[mesh] ESP-NOW telemetry ready ch="));
      Serial.println(ESPNOW_MESH_CHANNEL);
    }

    inline bool send_telemetry() {
      if (!ready()) return false;
      const device_state::DeviceState &st = device_state::state();
      char buf[128];
      int n = snprintf(
          buf,
          sizeof(buf),
          "{\"seq\":%lu,\"ap\":%u,\"ble\":%u,\"bat_mv\":%ld}",
          static_cast<unsigned long>(++tx_seq()),
          static_cast<unsigned>(st.wifi_ap_count),
          static_cast<unsigned>(st.ble_device_count),
          static_cast<long>(st.battery_mv)
      );
      if (n <= 0) return false;
      size_t len = static_cast<size_t>(n);
      if (static_cast<int>(len) > ESP_NOW.getMaxDataLen()) {
        len = static_cast<size_t>(ESP_NOW.getMaxDataLen());
      }
      return peer().send_bytes(reinterpret_cast<const uint8_t *>(buf), len);
    }

    inline void loop() {
      if (!ready()) return;
      unsigned long now = millis();
      if (now - last_tx_ms() >= ESPNOW_MESH_INTERVAL_MS) {
        last_tx_ms() = now;
        send_telemetry();
      }
    }

  }  // namespace espnow_mesh_mod

#endif  // FEATURE_ESPNOW_MESH

// ========================================================================= //
// Part 2: Sub-GHz LoRa transceiver via RadioLib (FEATURE_LORA_RADIO)
// ========================================================================= //
#if defined(FEATURE_LORA_RADIO)

  #include <SPI.h>
  #include <RadioLib.h>
  #include <stdio.h>

  #ifndef LORA_CS_PIN
    #define LORA_CS_PIN 10
  #endif
  #ifndef LORA_DIO1_PIN
    #define LORA_DIO1_PIN RADIOLIB_NC
  #endif
  #ifndef LORA_RST_PIN
    #define LORA_RST_PIN RADIOLIB_NC
  #endif
  #ifndef LORA_BUSY_PIN
    #define LORA_BUSY_PIN RADIOLIB_NC
  #endif
  #ifndef LORA_FREQ_MHZ
    #define LORA_FREQ_MHZ 915.0f
  #endif
  #ifndef LORA_INTERVAL_MS
    #define LORA_INTERVAL_MS 15000UL
  #endif

  namespace lora_radio_mod {

  #if defined(LORA_CHIP_SX1276) && LORA_CHIP_SX1276
    using Driver = SX1276;
  #else
    using Driver = SX1262;
  #endif

    inline volatile bool rx_irq_pending = false;

  #if defined(ESP8266) || defined(ESP32)
    static IRAM_ATTR void on_irq() {
      rx_irq_pending = true;
    }
  #else
    static void on_irq() {
      rx_irq_pending = true;
    }
  #endif

    inline Module &mod_bus() {
      static Module m(
          static_cast<uint32_t>(LORA_CS_PIN),
          static_cast<uint32_t>(LORA_DIO1_PIN),
          static_cast<uint32_t>(LORA_RST_PIN),
          static_cast<uint32_t>(LORA_BUSY_PIN)
      );
      return m;
    }

    inline Driver &radio() {
      static Driver drv(&mod_bus());
      return drv;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_beacon_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline uint32_t &tx_seq() {
      static uint32_t v = 0;
      return v;
    }

    inline void begin() {
  #if defined(LORA_SCK_PIN) && defined(LORA_MISO_PIN) && defined(LORA_MOSI_PIN)
      SPI.begin(LORA_SCK_PIN, LORA_MISO_PIN, LORA_MOSI_PIN, LORA_CS_PIN);
  #else
      SPI.begin();
  #endif

      ConfigLoRa_t cfg;
      cfg.frequency = RADIOLIB_UNIT_MEGA_FLT(LORA_FREQ_MHZ);
      cfg.bandwidth = RADIOLIB_UNIT_KILO(125);
      cfg.spreadingFactor = 9;
      cfg.codingRate = 7;

      int16_t rc = radio().begin(cfg);
      if (rc != RADIOLIB_ERR_NONE) {
        Serial.print(F("[lora] radio init code="));
        Serial.print(rc);
        Serial.println(F(" (hardware absent or wiring mismatch; continuing)"));
        ready() = false;
        return;
      }

      radio().setIrqAction(on_irq);
      radio().startReceive();
      ready() = true;
      last_beacon_ms() = millis();
      Serial.print(F("[lora] RadioLib LoRa ready freq_mhz="));
      Serial.println(LORA_FREQ_MHZ, 1);
    }

    inline bool send_packet(const String &payload) {
      if (!ready()) return false;
      int16_t rc = radio().transmit(
          reinterpret_cast<const uint8_t *>(payload.c_str()), payload.length()
      );
      radio().startReceive();
      if (rc == RADIOLIB_ERR_NONE) {
        device_state::set_status_rgb(0, 96, 32);
        return true;
      }
      Serial.print(F("[lora] tx failed code="));
      Serial.println(rc);
      return false;
    }

    inline void loop() {
      if (!ready()) return;

      if (rx_irq_pending) {
        rx_irq_pending = false;
        String msg;
        int16_t rc = radio().readData(msg);
        if (rc == RADIOLIB_ERR_NONE) {
          device_state::DeviceState &st = device_state::state();
          st.lora_rx_count++;
          st.lora_last_rssi = radio().getRSSI();
          st.lora_last_snr = radio().getSNR();
          device_state::copy_str(st.last_lora_msg, sizeof(st.last_lora_msg), msg.c_str());
          device_state::set_status_rgb(0, 128, 64);

          Serial.print(F("[lora] rx rssi="));
          Serial.print(st.lora_last_rssi, 1);
          Serial.print(F(" snr="));
          Serial.print(st.lora_last_snr, 1);
          Serial.print(F(" msg="));
          Serial.println(msg);
        }
        radio().startReceive();
      }

      unsigned long now = millis();
      if (now - last_beacon_ms() >= LORA_INTERVAL_MS) {
        last_beacon_ms() = now;
        const device_state::DeviceState &st = device_state::state();
        char pkt[80];
        snprintf(
            pkt,
            sizeof(pkt),
            "node=%lu bat=%ld ap=%u ble=%u",
            static_cast<unsigned long>(++tx_seq()),
            static_cast<long>(st.battery_mv),
            static_cast<unsigned>(st.wifi_ap_count),
            static_cast<unsigned>(st.ble_device_count)
        );
        send_packet(String(pkt));
      }
    }

  }  // namespace lora_radio_mod

#endif  // FEATURE_LORA_RADIO
