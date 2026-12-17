#pragma once
// oled_mod.h — SSD1306 128x64 I2C status display (FEATURE_OLED)
//
// Requires: OLED_SDA, OLED_SCL in user_config.h
// Optional: OLED_ADDR (default 0x3C), OLED_REFRESH_MS (default 1000)
// Libs:     adafruit/Adafruit SSD1306, adafruit/Adafruit GFX Library,
//           adafruit/Adafruit BusIO
//
// The panel is redrawn at most once per OLED_REFRESH_MS to keep the I2C bus
// free. All drawing is plain Adafruit_GFX text — no framebuffer in RAM.

#include <Arduino.h>

#if !defined(FEATURE_OLED)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <Wire.h>
  #include <Adafruit_GFX.h>
  #include <Adafruit_SSD1306.h>

  // Self-contained: pull in the status sources this module may reference.
  #ifdef FEATURE_WIFI
    #include "wifi_mod.h"
  #endif
  #ifdef FEATURE_DHT22
    #include "dht22_mod.h"
  #endif
  #ifdef FEATURE_RELAY
    #include "relay_mod.h"
  #endif

  #ifndef OLED_SDA
    #error "oled_mod.h: OLED_SDA is not defined in user_config.h"
  #endif
  #ifndef OLED_SCL
    #error "oled_mod.h: OLED_SCL is not defined in user_config.h"
  #endif
  #ifndef OLED_ADDR
    #define OLED_ADDR 0x3C
  #endif
  #ifndef OLED_WIDTH
    #define OLED_WIDTH 128
  #endif
  #ifndef OLED_HEIGHT
    #define OLED_HEIGHT 64
  #endif
  #ifndef OLED_REFRESH_MS
    #define OLED_REFRESH_MS 1000UL
  #endif

  namespace oled_mod {

    inline Adafruit_SSD1306 &display() {
      static Adafruit_SSD1306 d(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
      return d;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_draw_ms() {
      static unsigned long v = 0;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      #if defined(ESP8266)
        Wire.begin(OLED_SDA, OLED_SCL);
      #else
        Wire.begin(OLED_SDA, OLED_SCL);
      #endif

      if (!display().begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
        ready() = false;
        Serial.println(F("[oled] SSD1306 not found on I2C bus"));
        return;
      }
      ready() = true;
      display().clearDisplay();
      display().setTextSize(1);
      display().setTextColor(SSD1306_WHITE);
      display().setCursor(0, 0);
      display().println(F("Booting..."));
      display().display();
      Serial.println(F("[oled] SSD1306 ready"));
    }

    // Draw up to four lines of status text. Cheap enough to call every loop;
    // the refresh throttle lives here.
    inline void show(const String &l1,
                     const String &l2 = String(),
                     const String &l3 = String(),
                     const String &l4 = String()) {
      if (!ready()) return;
      const unsigned long now = millis();
      if (last_draw_ms() != 0 && (now - last_draw_ms()) < OLED_REFRESH_MS) return;
      last_draw_ms() = now;

      display().clearDisplay();
      display().setCursor(0, 0);
      display().setTextSize(1);
      display().println(l1);
      if (l2.length()) display().println(l2);
      if (l3.length()) display().println(l3);
      if (l4.length()) display().println(l4);
      display().display();
    }

    // Compose the default status page from whatever modules are compiled in.
    inline void loop() {
      if (!ready()) return;
      String l1 = F("ESP Status");
      String l2;
      String l3;
      String l4;

      #ifdef FEATURE_WIFI
        l2 = String(F("WiFi: ")) + (wifi_mod::connected() ? wifi_mod::ip() : String(F("down")));
      #endif
      #ifdef FEATURE_DHT22
        if (dht22_mod::valid()) {
          l3 = String(F("T:")) + String(dht22_mod::temperature_c(), 1) +
               F("C H:") + String(dht22_mod::humidity(), 0) + F("%");
        }
      #endif
      #ifdef FEATURE_RELAY
        l4 = String(F("Relay: ")) + (relay_mod::is_on() ? F("ON") : F("OFF"));
      #endif

      show(l1, l2, l3, l4);
    }

  }  // namespace oled_mod

#endif  // FEATURE_OLED
