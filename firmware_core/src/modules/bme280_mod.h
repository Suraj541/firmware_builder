#pragma once
// bme280_mod.h — BME280 temperature/humidity/pressure (FEATURE_BME280)
//
// Optional: BME_SDA, BME_SCL (default to the board I2C pins, injected by the
//           compiler), BME_ADDR (default 0x77)
// Libs:     adafruit/Adafruit BME280 Library, Adafruit Unified Sensor
//
// Readings are cached for 2 s so loop() callers never wait on the I2C bus.

#include <Arduino.h>

#if !defined(FEATURE_BME280)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <Wire.h>
  #include <Adafruit_Sensor.h>
  #include <Adafruit_BME280.h>

  #ifndef BME_SDA
    #error "bme280_mod.h: BME_SDA is not defined in user_config.h"
  #endif
  #ifndef BME_SCL
    #error "bme280_mod.h: BME_SCL is not defined in user_config.h"
  #endif
  #ifndef BME_ADDR
    #define BME_ADDR 0x77
  #endif
  #ifndef BME_INTERVAL_MS
    #define BME_INTERVAL_MS 2000UL
  #endif

  namespace bme280_mod {

    inline Adafruit_BME280 &sensor() {
      static Adafruit_BME280 b;
      return b;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_read_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline float &last_temp_c() {
      static float v = NAN;
      return v;
    }

    inline float &last_humidity() {
      static float v = NAN;
      return v;
    }

    inline float &last_pressure_hpa() {
      static float v = NAN;
      return v;
    }

    // Call once from setup().
    inline void begin() {
      Wire.begin(BME_SDA, BME_SCL);
      if (!sensor().begin(BME_ADDR)) {
        Serial.print(F("[bme280] not found at 0x"));
        Serial.println(BME_ADDR, HEX);
        return;
      }
      // Indoor-navigation-style oversampling: 2x each, normal mode.
      sensor().setSampling(Adafruit_BME280::MODE_NORMAL,
                           Adafruit_BME280::SAMPLING_X2,   // temperature
                           Adafruit_BME280::SAMPLING_X16,  // pressure
                           Adafruit_BME280::SAMPLING_X1,   // humidity
                           Adafruit_BME280::FILTER_X16,
                           Adafruit_BME280::STANDBY_MS_500);
      ready() = true;
      Serial.print(F("[bme280] ready on GPIO"));
      Serial.print(BME_SDA);
      Serial.print('/');
      Serial.println(BME_SCL);
    }

    // Call from loop().
    inline void loop() {
      if (!ready()) return;
      const unsigned long now = millis();
      if (last_read_ms() != 0 && (now - last_read_ms()) < BME_INTERVAL_MS) return;
      last_read_ms() = now;

      last_temp_c() = sensor().readTemperature();
      last_humidity() = sensor().readHumidity();
      last_pressure_hpa() = sensor().readPressure() / 100.0f;  // Pa -> hPa

      Serial.print(F("[bme280] T="));
      Serial.print(last_temp_c(), 1);
      Serial.print(F("C H="));
      Serial.print(last_humidity(), 1);
      Serial.print(F("% P="));
      Serial.print(last_pressure_hpa(), 1);
      Serial.println(F("hPa"));
    }

    inline bool valid() {
      return ready() && !isnan(last_temp_c()) && !isnan(last_pressure_hpa());
    }

    inline float temperature_c() { return last_temp_c(); }
    inline float humidity() { return last_humidity(); }
    inline float pressure_hpa() { return last_pressure_hpa(); }

  }  // namespace bme280_mod

#endif  // FEATURE_BME280
