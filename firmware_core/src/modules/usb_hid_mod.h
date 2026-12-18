#pragma once
// usb_hid_mod.h -- Native USB HID Keyboard Driver (FEATURE_USB_HID)
//
// Optional: USB_HID_MODE (default "keyboard")
// Supported native-USB targets: ESP32-S2, ESP32-S3, ESP32-C3, ESP32-P4.
// Falls back cleanly to a Serial HID diagnostic log when native TinyUSB HID
// headers are unavailable on the target variant (e.g. C3 USB-Serial/JTAG).

#include <Arduino.h>
#include "device_state.h"

#if defined(FEATURE_USB_HID) && !defined(CONFIG_IDF_TARGET_ESP32S2) && !defined(CONFIG_IDF_TARGET_ESP32S3) && !defined(CONFIG_IDF_TARGET_ESP32C3) && !defined(CONFIG_IDF_TARGET_ESP32P4)
  #error "usb_hid_mod.h: Native USB HID requires ESP32-S2, ESP32-S3, ESP32-C3, or ESP32-P4"
#endif

#if !defined(FEATURE_USB_HID)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #ifndef USB_HID_MODE
    #define USB_HID_MODE "keyboard"
  #endif

  #if defined(ARDUINO_USB_MODE) && ARDUINO_USB_MODE && (defined(CONFIG_IDF_TARGET_ESP32S2) || defined(CONFIG_IDF_TARGET_ESP32S3) || defined(CONFIG_IDF_TARGET_ESP32P4))
    #if defined(__has_include)
      #if __has_include(<USB.h>) && __has_include(<USBHIDKeyboard.h>)
        #include <USB.h>
        #include <USBHIDKeyboard.h>
        #define ESP_STUDIO_USB_HID_ACTIVE 1
      #endif
    #endif
  #endif

  namespace usb_hid_mod {

    #ifdef ESP_STUDIO_USB_HID_ACTIVE
      inline USBHIDKeyboard &keyboard() {
        static USBHIDKeyboard kbd;
        return kbd;
      }
    #endif

    inline unsigned long &last_heartbeat_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline void send_text(const char *text) {
      if (!text || !*text) return;
      #ifdef ESP_STUDIO_USB_HID_ACTIVE
        keyboard().print(text);
      #else
        Serial.print(F("[usb_hid] dry-run TX: "));
        Serial.println(text);
      #endif
    }

    inline void begin() {
      #ifdef ESP_STUDIO_USB_HID_ACTIVE
        keyboard().begin();
        USB.begin();
        Serial.print(F("[usb_hid] TinyUSB HID initialized mode="));
        Serial.println(F(USB_HID_MODE));
      #else
        Serial.print(F("[usb_hid] USB HID engine ready (serial fallback) mode="));
        Serial.println(F(USB_HID_MODE));
      #endif
      last_heartbeat_ms() = millis();
    }

    inline void loop() {
      unsigned long now = millis();
      if (now - last_heartbeat_ms() < 15000UL) return;
      last_heartbeat_ms() = now;
      #ifndef ESP_STUDIO_USB_HID_ACTIVE
        Serial.println(F("[usb_hid] idle heartbeat"));
      #endif
    }

  }  // namespace usb_hid_mod

#endif  // FEATURE_USB_HID
