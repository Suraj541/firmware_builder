#pragma once
// wifi_ble_scanner_mod.h -- Authorized Wi-Fi & BLE diagnostic scanner (FEATURE_NET_SCANNER)
//
// Optional: NET_SCAN_INTERVAL_MS (default 15000UL, clamped >= 3000UL)
//           NET_SCAN_BLE_MS      (default 3000UL, BLE async window in ms)
//
// Non-blocking passive diagnostic scanner outputting discovered Wi-Fi APs
// (SSID, RSSI, channel) and BLE advertisements/iBeacons to Serial, DeviceState,
// and connected Display / MQTT modules.
//
// ESP32 only (ESP8266 has no BLE stack and ESP32-P4 lacks integrated Wi-Fi/BLE).

#include <Arduino.h>
#include "device_state.h"

#if defined(FEATURE_NET_SCANNER) && (defined(ESP8266) || defined(CONFIG_IDF_TARGET_ESP32P4))
  #error "wifi_ble_scanner_mod.h: requires an ESP32 SoC with integrated Wi-Fi/BLE radio"
#endif

#if !defined(FEATURE_NET_SCANNER)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <stdio.h>

  #if !defined(CONFIG_IDF_TARGET_ESP32H2)
    #define NET_SCAN_HAS_WIFI 1
    #include <Network.h>
    #include <WiFi.h>
  #else
    #define NET_SCAN_HAS_WIFI 0
  #endif

  #if !defined(CONFIG_IDF_TARGET_ESP32S2)
    #define NET_SCAN_HAS_BLE 1
    #include <BLE.h>
  #else
    #define NET_SCAN_HAS_BLE 0
  #endif

  #ifndef NET_SCAN_INTERVAL_MS
    #define NET_SCAN_INTERVAL_MS 15000UL
  #endif
  #ifndef NET_SCAN_BLE_MS
    #define NET_SCAN_BLE_MS 3000UL
  #endif

  namespace wifi_ble_scanner_mod {

    inline unsigned long effective_interval_ms() {
      unsigned long v = NET_SCAN_INTERVAL_MS;
      return (v < 3000UL) ? 3000UL : v;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline bool &wifi_scanning() {
      static bool v = false;
      return v;
    }

    inline bool &ble_scanning() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_cycle_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline uint8_t &next_phase() {
      static uint8_t v = 0;  // 0 = Wi-Fi scan, 1 = BLE scan
      return v;
    }

    inline void update_summary() {
      device_state::DeviceState &st = device_state::state();
      snprintf(
          st.last_scan_summary,
          sizeof(st.last_scan_summary),
          "WiFi=%u APs, BLE=%u devs",
          static_cast<unsigned>(st.wifi_ap_count),
          static_cast<unsigned>(st.ble_device_count)
      );
    }

    inline void begin() {
  #if NET_SCAN_HAS_WIFI
      WiFi.enableSTA(true);
  #endif
  #if NET_SCAN_HAS_BLE
      BTStatus ble_st = BLE.begin("");
      if (ble_st != BTStatus::OK) {
        Serial.println(F("[scanner] BLE init deferred/unavailable"));
      }
  #endif
      ready() = true;
      last_cycle_ms() = millis();
      Serial.print(F("[scanner] diagnostic monitor ready interval_ms="));
      Serial.println(effective_interval_ms());
    }

    inline void poll_wifi_scan() {
  #if NET_SCAN_HAS_WIFI
      if (!wifi_scanning()) return;
      int16_t status = WiFi.scanComplete();
      if (status == WIFI_SCAN_RUNNING) return;

      device_state::DeviceState &st = device_state::state();
      if (status >= 0) {
        st.wifi_ap_count = static_cast<uint16_t>(status);
        int16_t shown = (status < 6) ? status : 6;
        Serial.print(F("[scanner] Wi-Fi scan complete APs="));
        Serial.println(status);
        for (int16_t i = 0; i < shown; ++i) {
          Serial.print(F("  ap: "));
          Serial.print(WiFi.SSID(i));
          Serial.print(F(" ch="));
          Serial.print(WiFi.channel(i));
          Serial.print(F(" rssi="));
          Serial.println(WiFi.RSSI(i));
        }
        device_state::set_status_rgb(0, 64, 128);
      } else {
        Serial.println(F("[scanner] Wi-Fi scan failed"));
      }
      WiFi.scanDelete();
      wifi_scanning() = false;
      update_summary();
  #endif
    }

    inline void poll_ble_scan() {
  #if NET_SCAN_HAS_BLE
      if (!ble_scanning()) return;
      BLEScan scanner = BLE.getScan();
      if (!scanner || scanner.isScanning()) return;

      BLEScan::Results res = scanner.getResults();
      device_state::DeviceState &st = device_state::state();
      st.ble_device_count = static_cast<uint16_t>(res.size());
      Serial.print(F("[scanner] BLE scan complete devs="));
      Serial.println(static_cast<unsigned>(res.size()));

      size_t limit = (res.size() < 6) ? res.size() : 6;
      for (size_t i = 0; i < limit; ++i) {
        BLEAdvertisedDevice dev = res.getDevice(i);
        Serial.print(F("  ble: "));
        Serial.print(dev.getAddress().toString());
        Serial.print(F(" rssi="));
        Serial.print(dev.getRSSI());
        if (dev.haveName()) {
          Serial.print(F(" name="));
          Serial.print(dev.getName());
        }
        if (dev.haveManufacturerData() && dev.getManufacturerCompanyId() == 0x004C) {
          Serial.print(F(" [Apple/iBeacon]"));
        }
        Serial.println();
      }
      scanner.clearResults();
      ble_scanning() = false;
      device_state::set_status_rgb(32, 0, 96);
      update_summary();
  #endif
    }

    inline void start_next_scan() {
      if (wifi_scanning() || ble_scanning()) return;

      uint8_t phase = next_phase();
      next_phase() = static_cast<uint8_t>((phase + 1) & 1);

  #if NET_SCAN_HAS_WIFI
      if (phase == 0 || !NET_SCAN_HAS_BLE) {
        int16_t rc = WiFi.scanNetworks(true /* async */, true /* show_hidden */);
        if (rc == WIFI_SCAN_RUNNING) {
          wifi_scanning() = true;
          return;
        }
      }
  #endif

  #if NET_SCAN_HAS_BLE
      BLEScan scanner = BLE.getScan();
      if (scanner) {
        scanner.setActiveScan(true);
        scanner.setInterval(120);
        scanner.setWindow(80);
        scanner.setFilterDuplicates(true);
        if (scanner.start(NET_SCAN_BLE_MS, false) == BTStatus::OK) {
          ble_scanning() = true;
        }
      }
  #endif
    }

    inline void loop() {
      if (!ready()) return;
      poll_wifi_scan();
      poll_ble_scan();

      unsigned long now = millis();
      if (!wifi_scanning() && !ble_scanning() && (now - last_cycle_ms() >= effective_interval_ms())) {
        last_cycle_ms() = now;
        start_next_scan();
      }
    }

  }  // namespace wifi_ble_scanner_mod

#endif  // FEATURE_NET_SCANNER
