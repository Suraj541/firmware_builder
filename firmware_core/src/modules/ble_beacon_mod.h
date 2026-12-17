#pragma once
// ble_beacon_mod.h — BLE manufacturer-specific beacon (FEATURE_BLE_BEACON)
//
// Optional: BLE_NAME (advertised device name), BLE_MANUFACTURER_ID
//           (16-bit company id, default 0xFFFF = test/unassigned)
//
// ESP32 only: the BLE stack is part of the Arduino core and is not present on
// ESP8266, so the feature is a compile-time error there rather than a silent
// no-op that ships a non-functional binary.
//
// The advertisement is a single legacy PDU: flags + complete local name +
// manufacturer data. That fits the 31-byte limit, so no extended advertising
// or scan response is required.

#include <Arduino.h>

#if defined(FEATURE_BLE_BEACON) && defined(ESP8266)
  #error "ble_beacon_mod.h: BLE is not available on ESP8266"
#endif

#if !defined(FEATURE_BLE_BEACON)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <BLEDevice.h>
  #include <BLEUtils.h>
  #include <BLEAdvertising.h>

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

    // Two payload bytes after the company id. Keeping them fixed makes the
    // beacon identifiable on the receiving side without a custom parser.
    inline uint16_t payload() {
      return 0xA55A;
    }

    // Call once from setup().
    inline void begin() {
      BLEDevice::init(BLE_NAME);

      BLEAdvertising *adv = BLEDevice::getAdvertising();

      BLEAdvertisementData data;
      data.setName(BLE_NAME);

      // Manufacturer data: company id (little-endian) then the payload.
      String mfg;
      mfg += static_cast<char>(BLE_MANUFACTURER_ID & 0xFF);
      mfg += static_cast<char>((BLE_MANUFACTURER_ID >> 8) & 0xFF);
      mfg += static_cast<char>(payload() & 0xFF);
      mfg += static_cast<char>((payload() >> 8) & 0xFF);
      data.setManufacturerData(mfg);

      adv->setAdvertisementData(data);
      adv->setScanResponse(false);
      adv->setMinPreferred(0x06);  // Apple-friendly interval hints
      adv->setMaxPreferred(0x12);

      BLEDevice::startAdvertising();
      ready() = true;

      Serial.print(F("[ble] advertising as "));
      Serial.print(F(BLE_NAME));
      Serial.print(F(" mfg=0x"));
      Serial.println(BLE_MANUFACTURER_ID, HEX);
    }

    // Call from loop(). The controller advertises autonomously; nothing to do.
    inline void loop() {}

    inline void stop() {
      if (!ready()) return;
      BLEDevice::stopAdvertising();
      ready() = false;
    }

  }  // namespace ble_beacon_mod

#endif  // FEATURE_BLE_BEACON
