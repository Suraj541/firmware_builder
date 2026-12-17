// main.cpp — orchestration only.
//
// Every hardware concern lives in a *_mod.h module. This file wires them
// together and contains no device logic of its own. Modules compile to
// nothing when their FEATURE_* macro is absent, so an unused feature costs
// zero flash and zero RAM.

#include <Arduino.h>

// user_config.h is generated per build. A build with zero features needs no
// configuration at all, so its absence is not an error.
#if defined(__has_include)
  #if __has_include("user_config.h")
    #include "user_config.h"
  #endif
#else
  #include "user_config.h"
#endif


#ifdef FEATURE_WIFI
  #include "wifi_mod.h"
#endif
#ifdef FEATURE_MQTT
  #include "mqtt_mod.h"
#endif
#ifdef FEATURE_DHT22
  #include "dht22_mod.h"
#endif
#ifdef FEATURE_RELAY
  #include "relay_mod.h"
#endif
#ifdef FEATURE_OLED
  #include "oled_mod.h"
#endif
#ifdef FEATURE_OTA
  #include "ota_mod.h"
#endif

void setup() {
  Serial.begin(115200);
  delay(50);  // let the UART settle before the first line
  Serial.println();
  Serial.println(F("=== firmware_core boot ==="));

  // Order matters: Wi-Fi first (MQTT/OTA depend on it), then local I/O.
  #ifdef FEATURE_WIFI
    wifi_mod::begin();
  #endif
  #ifdef FEATURE_RELAY
    relay_mod::begin();
  #endif
  #ifdef FEATURE_DHT22
    dht22_mod::begin();
  #endif
  #ifdef FEATURE_OLED
    oled_mod::begin();
  #endif
  #ifdef FEATURE_MQTT
    mqtt_mod::begin();
  #endif
  #ifdef FEATURE_OTA
    ota_mod::begin();
  #endif

  Serial.println(F("=== setup complete ==="));
}

void loop() {
  #ifdef FEATURE_WIFI
    wifi_mod::loop();
  #endif
  #ifdef FEATURE_MQTT
    mqtt_mod::loop();
  #endif
  #ifdef FEATURE_DHT22
    dht22_mod::loop();
    #ifdef FEATURE_MQTT
      // Publish only when a fresh reading landed (loop() throttles internally).
      static float last_published = NAN;
      const float t = dht22_mod::temperature_c();
      if (dht22_mod::valid() && (isnan(last_published) || t != last_published)) {
        last_published = t;
        char payload[48];
        snprintf(payload, sizeof(payload), "{\"t\":%.1f,\"h\":%.1f}",
                 static_cast<double>(dht22_mod::temperature_c()),
                 static_cast<double>(dht22_mod::humidity()));
        mqtt_mod::publish(payload);
      }
    #endif
  #endif
  #ifdef FEATURE_RELAY
    relay_mod::loop();
  #endif
  #ifdef FEATURE_OLED
    oled_mod::loop();
  #endif
  #ifdef FEATURE_OTA
    ota_mod::loop();
  #endif

  delay(2);  // yield to the Wi-Fi/OTA stacks
}

