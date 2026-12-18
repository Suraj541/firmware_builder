// main.cpp — orchestration only.
//
// Every hardware concern lives in a modules/*_mod.h driver. This file wires
// them together and contains no device logic of its own. Each module compiles
// to nothing when its FEATURE_* macro is absent, so an unused feature costs
// zero flash and zero RAM.
//
// Setup order is deliberate and documented at each step below.

#include <Arduino.h>

// user_config.h is generated per build by backend/compiler.py. A build with
// zero features needs no configuration at all, so its absence is not an error.
#if defined(__has_include)
  #if __has_include("user_config.h")
    #include "user_config.h"
  #endif
#else
  #include "user_config.h"
#endif

#include "modules/device_state.h"

// --------------------------------------------------------------------------- //
// Connectivity
// --------------------------------------------------------------------------- //
#ifdef FEATURE_WIFI
  #include "modules/wifi_mod.h"
#endif
#ifdef FEATURE_BLE_BEACON
  #include "modules/ble_beacon_mod.h"
#endif
#ifdef FEATURE_ESP_NOW
  #include "modules/esp_now_mod.h"
#endif
#ifdef FEATURE_NET_SCANNER
  #include "modules/wifi_ble_scanner_mod.h"
#endif
#if defined(FEATURE_ESPNOW_MESH) || defined(FEATURE_LORA_RADIO)
  #include "modules/espnow_lora_mod.h"
#endif
#ifdef FEATURE_CAPTIVE_PORTAL
  #include "modules/captive_portal_mod.h"
#endif

// --------------------------------------------------------------------------- //
// Telemetry
// --------------------------------------------------------------------------- //
#ifdef FEATURE_MQTT
  #include "modules/mqtt_mod.h"
#endif
#ifdef FEATURE_HTTP_WEBHOOK
  #include "modules/http_webhook_mod.h"
#endif
#ifdef FEATURE_WEBSOCKET
  #include "modules/websocket_mod.h"
#endif

// --------------------------------------------------------------------------- //
// Sensors
// --------------------------------------------------------------------------- //
#ifdef FEATURE_DHT22
  #include "modules/dht22_mod.h"
#endif
#ifdef FEATURE_BME280
  #include "modules/bme280_mod.h"
#endif
#ifdef FEATURE_MPU6050
  #include "modules/mpu6050_mod.h"
#endif
#ifdef FEATURE_ULTRASONIC
  #include "modules/ultrasonic_mod.h"
#endif

// --------------------------------------------------------------------------- //
// Actuators & UI
// --------------------------------------------------------------------------- //
#ifdef FEATURE_RELAY
  #include "modules/relay_mod.h"
#endif
#ifdef FEATURE_SERVO
  #include "modules/servo_mod.h"
#endif
#ifdef FEATURE_NEOPIXEL
  #include "modules/neopixel_mod.h"
#endif
#ifdef FEATURE_OLED
  #include "modules/oled_mod.h"
#endif
#ifdef FEATURE_TFT
  #include "modules/tft_mod.h"
#endif
#ifdef FEATURE_M5_UNIFIED
  #include "modules/m5_hardware_mod.h"
#endif
#ifdef FEATURE_IR_REMOTE
  #include "modules/ir_remote_mod.h"
#endif
#ifdef FEATURE_USB_HID
  #include "modules/usb_hid_mod.h"
#endif

// --------------------------------------------------------------------------- //
// System
// --------------------------------------------------------------------------- //
#ifdef FEATURE_OTA
  #include "modules/ota_mod.h"
#endif
#ifdef FEATURE_WEB_PORTAL
  #include "modules/web_file_portal_mod.h"
#endif
#ifdef FEATURE_DEEP_SLEEP
  #include "modules/deep_sleep_mod.h"
#endif
#ifdef FEATURE_SD_LOGGER
  #include "modules/sd_logger_mod.h"
#endif


void setup() {
  Serial.begin(115200);
  delay(50);  // let the UART settle before the first line
  Serial.println();
  Serial.println(F("=== firmware_core boot ==="));

  // Deep sleep must capture the wake reason before anything else touches the
  // reset cause.
  #ifdef FEATURE_DEEP_SLEEP
    deep_sleep_mod::capture_wake_reason();
  #endif

  // 0. Unified M5Stack hardware / power hold before peripheral init.
  #ifdef FEATURE_M5_UNIFIED
    m5_hardware_mod::begin();
  #endif

  // 1. Network bring-up first: telemetry, OTA and the portal all depend on it.
  #ifdef FEATURE_WIFI
    wifi_mod::begin();
  #endif
  #ifdef FEATURE_CAPTIVE_PORTAL
    captive_portal_mod::begin();
  #endif

  // 2. Radios that are independent of an association.
  #ifdef FEATURE_BLE_BEACON
    ble_beacon_mod::begin();
  #endif
  #ifdef FEATURE_ESP_NOW
    esp_now_mod::begin();
  #endif
  #ifdef FEATURE_NET_SCANNER
    wifi_ble_scanner_mod::begin();
  #endif
  #ifdef FEATURE_ESPNOW_MESH
    espnow_mesh_mod::begin();
  #endif
  #ifdef FEATURE_LORA_RADIO
    lora_radio_mod::begin();
  #endif

  // 3. Local I/O: outputs before inputs so an actuator is never left floating.
  #ifdef FEATURE_RELAY
    relay_mod::begin();
  #endif
  #ifdef FEATURE_SERVO
    servo_mod::begin();
  #endif
  #ifdef FEATURE_NEOPIXEL
    neopixel_mod::begin();
  #endif
  #ifdef FEATURE_OLED
    oled_mod::begin();
  #endif
  #ifdef FEATURE_TFT
    tft_mod::begin();
  #endif
  #ifdef FEATURE_IR_REMOTE
    ir_remote_mod::begin();
  #endif
  #ifdef FEATURE_USB_HID
    usb_hid_mod::begin();
  #endif

  // 4. Sensors.
  #ifdef FEATURE_DHT22
    dht22_mod::begin();
  #endif
  #ifdef FEATURE_BME280
    bme280_mod::begin();
  #endif
  #ifdef FEATURE_MPU6050
    mpu6050_mod::begin();
  #endif
  #ifdef FEATURE_ULTRASONIC
    ultrasonic_mod::begin();
  #endif

  // 5. Storage, then the network clients that may want to log to it.
  #ifdef FEATURE_SD_LOGGER
    sd_logger_mod::begin();
  #endif
  #ifdef FEATURE_MQTT
    mqtt_mod::begin();
  #endif
  #ifdef FEATURE_HTTP_WEBHOOK
    http_webhook_mod::begin();
  #endif
  #ifdef FEATURE_WEBSOCKET
    websocket_mod::begin();
  #endif
  #ifdef FEATURE_OTA
    ota_mod::begin();
  #endif
  #ifdef FEATURE_WEB_PORTAL
    web_file_portal_mod::begin();
  #endif

  // 6. Arm wake sources last: the timer should not start counting while the
  //    rest of setup is still running.
  #ifdef FEATURE_DEEP_SLEEP
    deep_sleep_mod::begin();
  #endif

  Serial.println(F("=== setup complete ==="));
}


// Builds one JSON telemetry line from whatever sensors are enabled and pushes
// it over every enabled transport. Kept in one place so adding a transport
// does not mean re-deriving the payload.
#if defined(FEATURE_MQTT) || defined(FEATURE_WEBSOCKET)
static void publish_telemetry() {
  char payload[192];
  float t = NAN;
  float h = NAN;
  float p = NAN;
  float d = NAN;

  #ifdef FEATURE_DHT22
    if (dht22_mod::valid()) {
      t = dht22_mod::temperature_c();
      h = dht22_mod::humidity();
    }
  #endif
  #ifdef FEATURE_BME280
    if (bme280_mod::valid()) {
      t = bme280_mod::temperature_c();
      h = bme280_mod::humidity();
      p = bme280_mod::pressure_hpa();
    }
  #endif
  #ifdef FEATURE_ULTRASONIC
    if (ultrasonic_mod::valid()) d = ultrasonic_mod::distance_cm();
  #endif

  long rssi = 0;
  #ifdef FEATURE_WIFI
    rssi = static_cast<long>(wifi_mod::rssi());
  #endif

  snprintf(payload, sizeof(payload),
           "{\"t\":%.1f,\"h\":%.1f,\"p\":%.1f,\"d\":%.1f,\"rssi\":%ld}",
           static_cast<double>(t), static_cast<double>(h),
           static_cast<double>(p), static_cast<double>(d), rssi);

  #ifdef FEATURE_MQTT
    mqtt_mod::publish(payload);
  #endif
  #ifdef FEATURE_WEBSOCKET
    websocket_mod::send(payload);
  #endif
}
#endif


void loop() {
  #ifdef FEATURE_WIFI
    wifi_mod::loop();
  #endif
  #ifdef FEATURE_CAPTIVE_PORTAL
    captive_portal_mod::loop();
  #endif
  #ifdef FEATURE_BLE_BEACON
    ble_beacon_mod::loop();
  #endif
  #ifdef FEATURE_ESP_NOW
    esp_now_mod::loop();
  #endif
  #ifdef FEATURE_NET_SCANNER
    wifi_ble_scanner_mod::loop();
  #endif
  #ifdef FEATURE_ESPNOW_MESH
    espnow_mesh_mod::loop();
  #endif
  #ifdef FEATURE_LORA_RADIO
    lora_radio_mod::loop();
  #endif

  #ifdef FEATURE_DHT22
    dht22_mod::loop();
  #endif
  #ifdef FEATURE_BME280
    bme280_mod::loop();
  #endif
  #ifdef FEATURE_MPU6050
    mpu6050_mod::loop();
  #endif
  #ifdef FEATURE_ULTRASONIC
    ultrasonic_mod::loop();
  #endif

  #ifdef FEATURE_RELAY
    relay_mod::loop();
  #endif
  #ifdef FEATURE_SERVO
    servo_mod::loop();
  #endif
  #ifdef FEATURE_NEOPIXEL
    neopixel_mod::loop();
  #endif
  #ifdef FEATURE_OLED
    oled_mod::loop();
  #endif
  #ifdef FEATURE_TFT
    tft_mod::loop();
  #endif
  #ifdef FEATURE_M5_UNIFIED
    m5_hardware_mod::loop();
  #endif
  #ifdef FEATURE_IR_REMOTE
    ir_remote_mod::loop();
  #endif
  #ifdef FEATURE_USB_HID
    usb_hid_mod::loop();
  #endif

  #ifdef FEATURE_SD_LOGGER
    sd_logger_mod::loop();
  #endif
  #ifdef FEATURE_MQTT
    mqtt_mod::loop();
  #endif
  #ifdef FEATURE_HTTP_WEBHOOK
    http_webhook_mod::loop();
  #endif
  #ifdef FEATURE_WEBSOCKET
    websocket_mod::loop();
  #endif
  #ifdef FEATURE_OTA
    ota_mod::loop();
  #endif
  #ifdef FEATURE_WEB_PORTAL
    web_file_portal_mod::loop();
  #endif
  #ifdef FEATURE_DEEP_SLEEP
    deep_sleep_mod::loop();
  #endif

  // Publish only when a fresh reading landed. The sensor modules throttle
  // internally, so comparing the cached value is sufficient.
  #if defined(FEATURE_MQTT) || defined(FEATURE_WEBSOCKET)
    static float last_published = NAN;
    float current = NAN;
    #ifdef FEATURE_DHT22
      if (dht22_mod::valid()) current = dht22_mod::temperature_c();
    #endif
    #ifdef FEATURE_BME280
      if (bme280_mod::valid()) current = bme280_mod::temperature_c();
    #endif
    if (!isnan(current) && (isnan(last_published) || current != last_published)) {
      last_published = current;
      publish_telemetry();
    }
  #endif

  delay(2);  // yield to the Wi-Fi/BLE/OTA stacks
}
