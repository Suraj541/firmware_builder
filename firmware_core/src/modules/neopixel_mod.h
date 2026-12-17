#pragma once
// neopixel_mod.h — addressable RGB strip (FEATURE_NEOPIXEL)
//
// Requires: NEOPIXEL_PIN in user_config.h
// Optional: NEOPIXEL_COUNT (default 16), NEOPIXEL_BRIGHTNESS (default 64)
// Libs:     adafruit/Adafruit NeoPixel
//
// Brightness is capped at compile time because a 300-LED strip at full white
// draws ~18 A and will brown out a USB supply. The cap is applied with
// setBrightness(), which scales in the library rather than in this module, so
// colour values stay in their natural 0..255 range.

#include <Arduino.h>

#if !defined(FEATURE_NEOPIXEL)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <Adafruit_NeoPixel.h>
  #include "device_state.h"

  #ifndef NEOPIXEL_PIN
    #error "neopixel_mod.h: NEOPIXEL_PIN is not defined in user_config.h"
  #endif
  #ifndef NEOPIXEL_COUNT
    #define NEOPIXEL_COUNT 16
  #endif
  #ifndef NEOPIXEL_BRIGHTNESS
    #define NEOPIXEL_BRIGHTNESS 64
  #endif

  namespace neopixel_mod {

    inline Adafruit_NeoPixel &strip() {
      // NEO_GRB + NEO_KHZ800 is the WS2812B default; change here for RGBW.
      static Adafruit_NeoPixel s(NEOPIXEL_COUNT, NEOPIXEL_PIN,
                                 NEO_GRB + NEO_KHZ800);
      return s;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      strip().begin();
      strip().setBrightness(NEOPIXEL_BRIGHTNESS);
      strip().clear();
      strip().show();
      ready() = true;
      Serial.print(F("[neopixel] "));
      Serial.print(NEOPIXEL_COUNT);
      Serial.print(F(" px on GPIO"));
      Serial.print(NEOPIXEL_PIN);
      Serial.print(F(" brightness "));
      Serial.println(NEOPIXEL_BRIGHTNESS);
    }

    // Call from loop(). Mirrors status_r/g/b from DeviceState on change.
    inline void loop() {
      if (!ready()) return;
      device_state::DeviceState &st = device_state::state();
      if (st.status_led_dirty) {
        st.status_led_dirty = false;
        strip().setPixelColor(0, strip().Color(st.status_r, st.status_g, st.status_b));
        strip().show();
      }
    }

    inline void set_pixel(uint16_t index, uint8_t r, uint8_t g, uint8_t b) {
      if (!ready() || index >= strip().numPixels()) return;
      strip().setPixelColor(index, strip().Color(r, g, b));
    }

    inline void fill(uint8_t r, uint8_t g, uint8_t b) {
      if (!ready()) return;
      strip().fill(strip().Color(r, g, b));
      strip().show();
    }

    inline void show() {
      if (!ready()) return;
      strip().show();
    }

    inline void clear() {
      if (!ready()) return;
      strip().clear();
      strip().show();
    }

    inline uint16_t count() {
      return NEOPIXEL_COUNT;
    }

  }  // namespace neopixel_mod

#endif  // FEATURE_NEOPIXEL
