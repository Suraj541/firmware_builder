#pragma once
// m5_hardware_mod.h -- M5Stack / M5Unified hardware auto-detect (FEATURE_M5_UNIFIED)
//
// Auto-detects M5Stack displays (StickC Plus2, Cardputer, Core2, AtomS3),
// polls hardware buttons (BtnA/BtnB/BtnC) and battery voltage, and publishes
// board state into device_state::state().
//
// ESP32 only (M5Unified targets the ESP32 family).

#include <Arduino.h>
#include "device_state.h"

#if defined(FEATURE_M5_UNIFIED) && defined(ESP8266)
  #error "m5_hardware_mod.h: M5Unified is not supported on ESP8266"
#endif

#if !defined(FEATURE_M5_UNIFIED)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <M5Unified.h>

  #ifndef M5_REFRESH_MS
    #define M5_REFRESH_MS 1000UL
  #endif

  namespace m5_hardware_mod {

    inline const char *board_label(m5::board_t board) {
      switch (board) {
        case m5::board_t::board_M5StickCPlus2:  return "M5StickCPlus2";
        case m5::board_t::board_M5StickCPlus:   return "M5StickCPlus";
        case m5::board_t::board_M5StickC:       return "M5StickC";
        case m5::board_t::board_M5Cardputer:    return "M5Cardputer";
        case m5::board_t::board_M5CardputerADV: return "M5CardputerADV";
        case m5::board_t::board_M5StackCore2:   return "M5StackCore2";
        case m5::board_t::board_M5StackCoreS3:  return "M5StackCoreS3";
        case m5::board_t::board_M5Stack:        return "M5StackCore";
        case m5::board_t::board_M5AtomS3:       return "M5AtomS3";
        default:                                return "ESP32-Generic";
      }
    }

    inline unsigned long &last_draw_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline void update_battery_state() {
      device_state::DeviceState &st = device_state::state();
      int32_t mv = M5.Power.getBatteryVoltage();
      st.battery_mv = mv;
      if (mv > 2500 && mv <= 4500) {
        int32_t pct = (mv - 3300) * 100 / (4200 - 3300);
        if (pct < 0) pct = 0;
        if (pct > 100) pct = 100;
        st.battery_pct = static_cast<int8_t>(pct);
      } else {
        st.battery_pct = -1;
      }
    }

    inline void render_dashboard() {
      if (M5.Display.width() <= 0 || M5.Display.height() <= 0) return;
      const device_state::DeviceState &st = device_state::state();

      M5.Display.startWrite();
      M5.Display.fillScreen(TFT_BLACK);
      M5.Display.setTextColor(TFT_CYAN, TFT_BLACK);
      M5.Display.setTextSize(1);
      M5.Display.setCursor(4, 4);
      M5.Display.printf("%s", st.board_name);

      M5.Display.setTextColor(TFT_WHITE, TFT_BLACK);
      M5.Display.setCursor(4, 18);
      if (st.battery_mv > 0) {
        M5.Display.printf("BAT: %ldmV (%d%%)", static_cast<long>(st.battery_mv), st.battery_pct);
      } else {
        M5.Display.print("BAT: USB/Ext");
      }

      M5.Display.setCursor(4, 32);
      M5.Display.printf("WiFi AP:%u BLE:%u", st.wifi_ap_count, st.ble_device_count);

      M5.Display.setCursor(4, 46);
      M5.Display.printf("IR:%s", st.last_ir_code);

      M5.Display.setCursor(4, 60);
      M5.Display.printf("LoRa:%lu NOW:%lu",
                        static_cast<unsigned long>(st.lora_rx_count),
                        static_cast<unsigned long>(st.espnow_rx_count));

      M5.Display.setCursor(4, 74);
      M5.Display.printf("Btn A:%d B:%d C:%d",
                        st.btn_a_pressed ? 1 : 0,
                        st.btn_b_pressed ? 1 : 0,
                        st.btn_c_pressed ? 1 : 0);
      M5.Display.endWrite();
    }

    // Call once from setup().
    inline void begin() {
      auto cfg = M5.config();
      cfg.serial_baudrate = 0;  // main.cpp initializes Serial at 115200
      cfg.internal_imu = false; // prevent slow probe on boards without IMU
      cfg.internal_mic = false;
      M5.begin(cfg);

      device_state::DeviceState &st = device_state::state();
      const char *label = board_label(M5.getBoard());
      device_state::copy_str(st.board_name, sizeof(st.board_name), label);
      st.has_display = (M5.Display.width() > 0 && M5.Display.height() > 0);
      update_battery_state();

      if (st.has_display) {
        M5.Display.setRotation(1);
        render_dashboard();
      }

      ready() = true;
      Serial.print(F("[m5] board="));
      Serial.print(st.board_name);
      Serial.print(F(" display="));
      Serial.print(M5.Display.width());
      Serial.print('x');
      Serial.print(M5.Display.height());
      Serial.print(F(" bat_mv="));
      Serial.println(st.battery_mv);
    }

    // Call every loop() pass.
    inline void loop() {
      if (!ready()) return;
      M5.update();

      device_state::DeviceState &st = device_state::state();
      bool changed = false;

      bool a = M5.BtnA.isPressed();
      bool b = M5.BtnB.isPressed();
      bool c = M5.BtnC.isPressed();
      if (a != st.btn_a_pressed || b != st.btn_b_pressed || c != st.btn_c_pressed) {
        st.btn_a_pressed = a;
        st.btn_b_pressed = b;
        st.btn_c_pressed = c;
        changed = true;
        if (M5.BtnA.wasPressed()) Serial.println(F("[m5] BtnA pressed"));
        if (M5.BtnB.wasPressed()) Serial.println(F("[m5] BtnB pressed"));
        if (M5.BtnC.wasPressed()) Serial.println(F("[m5] BtnC pressed"));
      }

      unsigned long now = millis();
      if (changed || (now - last_draw_ms() >= M5_REFRESH_MS)) {
        last_draw_ms() = now;
        update_battery_state();
        if (st.has_display) {
          render_dashboard();
        }
      }
    }

  }  // namespace m5_hardware_mod

#endif  // FEATURE_M5_UNIFIED
