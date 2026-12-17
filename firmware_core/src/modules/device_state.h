#pragma once
// device_state.h -- Shared cross-module telemetry & UI state.
//
// Header-only inline singleton so any enabled driver module can publish and
// observe board status without ODR conflicts or heap fragmentation in loop().

#include <Arduino.h>
#include <stdint.h>
#include <string.h>

namespace device_state {

struct DeviceState {
  char board_name[32];
  bool has_display;
  int32_t battery_mv;
  int8_t battery_pct;

  bool btn_a_pressed;
  bool btn_b_pressed;
  bool btn_c_pressed;

  bool wifi_connected;
  char wifi_ip[20];
  int32_t wifi_rssi;

  uint16_t wifi_ap_count;
  uint16_t ble_device_count;
  char last_scan_summary[96];

  char last_ir_code[48];
  uint32_t ir_rx_count;

  uint32_t espnow_rx_count;
  uint32_t lora_rx_count;
  float lora_last_rssi;
  float lora_last_snr;
  char last_lora_msg[64];

  bool web_portal_active;
  bool littlefs_ready;

  uint8_t status_r;
  uint8_t status_g;
  uint8_t status_b;
  bool status_led_dirty;
};

inline DeviceState &state() {
  static DeviceState s = {
    "Generic-ESP",  // board_name
    false,          // has_display
    -1,             // battery_mv
    -1,             // battery_pct
    false,          // btn_a_pressed
    false,          // btn_b_pressed
    false,          // btn_c_pressed
    false,          // wifi_connected
    "0.0.0.0",      // wifi_ip
    0,              // wifi_rssi
    0,              // wifi_ap_count
    0,              // ble_device_count
    "none",         // last_scan_summary
    "none",         // last_ir_code
    0,              // ir_rx_count
    0,              // espnow_rx_count
    0,              // lora_rx_count
    0.0f,           // lora_last_rssi
    0.0f,           // lora_last_snr
    "none",         // last_lora_msg
    false,          // web_portal_active
    false,          // littlefs_ready
    0, 32, 16,      // status_r, status_g, status_b (idle teal)
    true            // status_led_dirty
  };
  return s;
}

inline void copy_str(char *dst, size_t cap, const char *src) {
  if (!dst || cap == 0) return;
  if (!src) {
    dst[0] = '\0';
    return;
  }
  strncpy(dst, src, cap - 1);
  dst[cap - 1] = '\0';
}

inline void set_status_rgb(uint8_t r, uint8_t g, uint8_t b) {
  DeviceState &st = state();
  if (st.status_r != r || st.status_g != g || st.status_b != b) {
    st.status_r = r;
    st.status_g = g;
    st.status_b = b;
    st.status_led_dirty = true;
  }
}

}  // namespace device_state
