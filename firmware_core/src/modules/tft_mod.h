#pragma once
// tft_mod.h — SPI TFT status panel, ST7735/ST7789 (FEATURE_TFT)
//
// Requires: TFT_CS_PIN, TFT_DC_PIN in user_config.h
// Optional: TFT_RST_PIN, TFT_SCK_PIN, TFT_MOSI_PIN, TFT_BL_PIN
// Libs:     adafruit/Adafruit ST7735 and ST7789 Library, Adafruit GFX, BusIO
//
// Hardware SPI is used (SPI.begin with explicit pins when supplied), so the
// panel refresh does not bit-bang. If TFT_RST_PIN is omitted the panel is reset
// in software via the library (-1).
//
// The panel is redrawn at most once per TFT_REFRESH_MS to keep SPI traffic
// bounded; a full-screen fill on a 160x128 ST7735 takes ~10 ms at 8 MHz.

#include <Arduino.h>

#if !defined(FEATURE_TFT)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <SPI.h>
  #include <Adafruit_GFX.h>
  #include <Adafruit_ST7735.h>

  #ifndef TFT_CS_PIN
    #error "tft_mod.h: TFT_CS_PIN is not defined in user_config.h"
  #endif
  #ifndef TFT_DC_PIN
    #error "tft_mod.h: TFT_DC_PIN is not defined in user_config.h"
  #endif
  #ifndef TFT_RST_PIN
    #define TFT_RST_PIN -1
  #endif
  #ifndef TFT_REFRESH_MS
    #define TFT_REFRESH_MS 1000UL
  #endif

  // Self-contained: pull in the status source this module references.
  #ifdef FEATURE_WIFI
    #include "wifi_mod.h"
  #endif

  namespace tft_mod {

    inline Adafruit_ST7735 &display() {
      static Adafruit_ST7735 d(TFT_CS_PIN, TFT_DC_PIN, TFT_RST_PIN);
      return d;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_refresh_ms() {
      static unsigned long v = 0;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      #if defined(TFT_SCK_PIN) && defined(TFT_MOSI_PIN)
        SPI.begin(TFT_SCK_PIN, -1, TFT_MOSI_PIN, TFT_CS_PIN);
      #else
        SPI.begin();
      #endif

      display().initR(INITR_BLACKTAB);
      display().setRotation(1);
      display().fillScreen(ST77XX_BLACK);
      display().setTextColor(ST77XX_WHITE);
      display().setTextSize(1);
      display().setCursor(0, 0);
      display().println(F("booting..."));

      #ifdef TFT_BL_PIN
        pinMode(TFT_BL_PIN, OUTPUT);
        digitalWrite(TFT_BL_PIN, HIGH);
      #endif

      ready() = true;
      Serial.print(F("[tft] CS=GPIO"));
      Serial.print(TFT_CS_PIN);
      Serial.print(F(" DC=GPIO"));
      Serial.println(TFT_DC_PIN);
    }

    // Call from loop(). Throttled full redraw of a two-line status header.
    inline void loop() {
      if (!ready()) return;
      const unsigned long now = millis();
      if (last_refresh_ms() != 0 && (now - last_refresh_ms()) < TFT_REFRESH_MS) return;
      last_refresh_ms() = now;

      display().fillScreen(ST77XX_BLACK);
      display().setCursor(0, 0);
      display().setTextColor(ST77XX_CYAN);
      display().println(F("ESP firmware"));
      display().setTextColor(ST77XX_WHITE);
      display().print(F("uptime "));
      display().print(now / 1000UL);
      display().println(F(" s"));

      #ifdef FEATURE_WIFI
        display().print(F("ip "));
        display().println(wifi_mod::ip());
      #endif
    }

    inline Adafruit_GFX &gfx() {
      return display();
    }

  }  // namespace tft_mod

#endif  // FEATURE_TFT
