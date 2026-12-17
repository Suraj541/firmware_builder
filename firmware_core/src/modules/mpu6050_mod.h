#pragma once
// mpu6050_mod.h — MPU6050 accelerometer + gyroscope (FEATURE_MPU6050)
//
// Optional: MPU_SDA, MPU_SCL (board I2C pins), MPU_ADDR (default 0x68)
// Libs:     adafruit/Adafruit MPU6050
//
// Sampled at 10 Hz and cached. The driver does not enable the DMP; raw
// acceleration (g) and rotation (deg/s) are enough for telemetry and keep the
// flash cost down.

#include <Arduino.h>

#if !defined(FEATURE_MPU6050)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <Wire.h>
  #include <Adafruit_MPU6050.h>
  #include <Adafruit_Sensor.h>

  #ifndef MPU_SDA
    #error "mpu6050_mod.h: MPU_SDA is not defined in user_config.h"
  #endif
  #ifndef MPU_SCL
    #error "mpu6050_mod.h: MPU_SCL is not defined in user_config.h"
  #endif
  #ifndef MPU_ADDR
    #define MPU_ADDR 0x68
  #endif
  #ifndef MPU_INTERVAL_MS
    #define MPU_INTERVAL_MS 100UL
  #endif

  namespace mpu6050_mod {

    inline Adafruit_MPU6050 &sensor() {
      static Adafruit_MPU6050 m;
      return m;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline unsigned long &last_read_ms() {
      static unsigned long v = 0;
      return v;
    }

    // Cached sample: acceleration in g, rotation in deg/s.
    inline float *accel_g() {
      static float v[3] = {NAN, NAN, NAN};
      return v;
    }

    inline float *gyro_dps() {
      static float v[3] = {NAN, NAN, NAN};
      return v;
    }

    // Call once from setup().
    inline void begin() {
      Wire.begin(MPU_SDA, MPU_SCL);
      if (!sensor().begin(MPU_ADDR)) {
        Serial.print(F("[mpu6050] not found at 0x"));
        Serial.println(MPU_ADDR, HEX);
        return;
      }
      sensor().setAccelerometerRange(MPU6050_RANGE_8_G);
      sensor().setGyroRange(MPU6050_RANGE_500_DEG);
      sensor().setFilterBandwidth(MPU6050_BAND_21_HZ);
      ready() = true;
      Serial.print(F("[mpu6050] ready on GPIO"));
      Serial.print(MPU_SDA);
      Serial.print('/');
      Serial.println(MPU_SCL);
    }

    // Call from loop().
    inline void loop() {
      if (!ready()) return;
      const unsigned long now = millis();
      if (last_read_ms() != 0 && (now - last_read_ms()) < MPU_INTERVAL_MS) return;
      last_read_ms() = now;

      sensors_event_t a, g, temp;
      sensor().getEvent(&a, &g, &temp);

      accel_g()[0] = a.acceleration.x / 9.80665f;
      accel_g()[1] = a.acceleration.y / 9.80665f;
      accel_g()[2] = a.acceleration.z / 9.80665f;

      gyro_dps()[0] = g.gyro.x * 57.2958f;
      gyro_dps()[1] = g.gyro.y * 57.2958f;
      gyro_dps()[2] = g.gyro.z * 57.2958f;
    }

    inline bool valid() {
      return ready() && !isnan(accel_g()[0]);
    }

    inline float temperature_c() {
      if (!ready()) return NAN;
      sensors_event_t a, g, t;
      sensor().getEvent(&a, &g, &t);
      return t.temperature;
    }

  }  // namespace mpu6050_mod

#endif  // FEATURE_MPU6050
