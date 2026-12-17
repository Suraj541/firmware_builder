#pragma once
// ble_beacon_mod.h — BLE manufacturer-specific beacon (FEATURE_BLE_BEACON)
//
// Optional: BLE_NAME (advertised device name, default "esp-beacon")
//           BLE_MANUFACTURER_ID (16-bit company id, default 0xFFFF = test)
//
// ESP32 only: the BLE stack is part of the Arduino core and is not present on
// ESP8266, so the feature is a compile-time error there rather than a silent
// no-op that ships a non-functional binary.
//
// API NOTE: Arduino-ESP32 4.x replaced the old BLEDevice.h/BLEAdvertising
// classes with a unified, stack-agnostic API: a global `BLE` singleton
// (BLE.h), `BLE::getAdvertising()` returning BLEAdvertising by value, and
// `BTStatus` return codes. This module targets 4.x. On a 2.x/3.x core the
// include fails loudly, which correctly signals that the platform needs
// upgrading rather than silently mis-compiling.
//
// The advertisement is a single legacy PDU (flags + complete local name +
// manufacturer data), which fits the 31-byte limit without a scan response.

#include <Arduino.h>

#if defined(FEATURE_BLE_BEACON) && defined(ESP8266)
  #error "ble_beacon_mod.h: BLE is not available on ESP8266"
#endif

#if !defined(FEATURE_BLE_BEACON)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <BLE.h>

  #ifndef BLE_NAME
    #define BLE_NAME "esp-beacon"
  #endif
  #ifndef BLE_MANUFACTURER_ID
    #define BLE_MANUFACTURER_ID 0xFFFF
  #endif

  namespace ble_beacon_mod {

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    // Two fixed payload bytes after the company id, so a receiver can identify
    // this beacon without a custom parser.
    inline uint16_t payload() {
      return 0xA55A;
    }

    // Call once from setup().
    inline void begin() {
      if (BLE.begin(BLE_NAME) != BTStatus::OK) {
        Serial.println(F("[ble] init failed"));
        return;
      }

      BLEAdvertisementData data;
      data.setName(BLE_NAME);

      // Manufacturer payload: two fixed bytes, so a receiver can identify this
      // beacon without a custom parser. The company id is passed separately.
      uint8_t mfg[2] = {
        static_cast<uint8_t>(payload() & 0xFF),
        static_cast<uint8_t>((payload() >> 8) & 0xFF),
      };
      data.setManufacturerData(
          static_cast<uint16_t>(BLE_MANUFACTURER_ID), mfg, sizeof(mfg));

      BLEAdvertising adv = BLE.getAdvertising();
      adv.setAdvertisementData(data);
      adv.setScanResponse(false);
      adv.setMinPreferred(0x06);  // Apple-friendly interval hints
      adv.setMaxPreferred(0x12);

      if (adv.start() != BTStatus::OK) {
        Serial.println(F("[ble] advertising failed"));
        return;
      }

      ready() = true;
      Serial.print(F("[ble] advertising as "));
      Serial.print(F(BLE_NAME));
      Serial.print(F(" mfg=0x"));
      Serial.println(BLE_MANUFACTURER_ID, HEX);
    }

    // Call from loop(). The controller advertises autonomously.
    inline void loop() {}

    inline void stop() {
      if (!ready()) return;
      BLE.stopAdvertising();
      ready() = false;
    }

  }  // namespace ble_beacon_mod

#endif  // FEATURE_BLE_BEACON
