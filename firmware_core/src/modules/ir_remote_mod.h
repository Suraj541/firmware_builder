#pragma once
// ir_remote_mod.h -- Universal IR receiver & NEC/Sony transmitter (FEATURE_IR_REMOTE)
//
// Requires at least one of IR_TX_PIN or IR_RX_PIN (typically IR_TX_PIN from
// features_catalog.json; optional IR_RX_PIN for capture/decode).

#include <Arduino.h>
#include "device_state.h"

#if !defined(FEATURE_IR_REMOTE)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #include <IRremoteESP8266.h>
  #include <IRrecv.h>
  #include <IRsend.h>
  #include <IRutils.h>
  #include <stdio.h>

  #ifndef IR_TX_PIN
    #define IR_TX_PIN -1
  #endif
  #ifndef IR_RX_PIN
    #define IR_RX_PIN -1
  #endif

  namespace ir_remote_mod {

    inline bool &ready() {
      static bool v = false;
      return v;
    }

  #if (IR_TX_PIN >= 0)
    inline IRsend &sender() {
      static IRsend tx(static_cast<uint16_t>(IR_TX_PIN));
      return tx;
    }
  #endif

  #if (IR_RX_PIN >= 0)
    inline IRrecv &receiver() {
      static IRrecv rx(static_cast<uint16_t>(IR_RX_PIN), 256, 30, true);
      return rx;
    }

    inline decode_results &rx_results() {
      static decode_results res;
      return res;
    }
  #endif

    inline void begin() {
  #if (IR_TX_PIN >= 0)
      sender().begin();
      Serial.print(F("[ir] TX ready GPIO"));
      Serial.println(IR_TX_PIN);
  #endif
  #if (IR_RX_PIN >= 0)
      receiver().enableIRIn();
      Serial.print(F("[ir] RX ready GPIO"));
      Serial.println(IR_RX_PIN);
  #endif
      ready() = true;
    }

    inline bool send_nec(uint64_t code, uint16_t nbits = kNECBits) {
  #if (IR_TX_PIN >= 0)
      if (!ready()) return false;
      sender().sendNEC(code, nbits);
      snprintf(device_state::state().last_ir_code,
               sizeof(device_state::state().last_ir_code),
               "TX:NEC:0x%llX",
               static_cast<unsigned long long>(code));
      device_state::set_status_rgb(64, 32, 0);
      Serial.print(F("[ir] sent "));
      Serial.println(device_state::state().last_ir_code);
      return true;
  #else
      (void)code;
      (void)nbits;
      return false;
  #endif
    }

    inline bool send_sony(uint64_t code, uint16_t nbits = kSony12Bits) {
  #if (IR_TX_PIN >= 0)
      if (!ready()) return false;
      sender().sendSony(code, nbits, kSonyMinRepeat);
      snprintf(device_state::state().last_ir_code,
               sizeof(device_state::state().last_ir_code),
               "TX:SONY:0x%llX",
               static_cast<unsigned long long>(code));
      device_state::set_status_rgb(64, 32, 0);
      Serial.print(F("[ir] sent "));
      Serial.println(device_state::state().last_ir_code);
      return true;
  #else
      (void)code;
      (void)nbits;
      return false;
  #endif
    }

    inline void loop() {
  #if (IR_RX_PIN >= 0)
      if (!ready()) return;
      decode_results &res = rx_results();
      if (receiver().decode(&res)) {
        String proto = typeToString(res.decode_type, res.repeat);
        snprintf(
            device_state::state().last_ir_code,
            sizeof(device_state::state().last_ir_code),
            "%s:0x%llX",
            proto.c_str(),
            static_cast<unsigned long long>(res.value)
        );
        device_state::state().ir_rx_count++;
        device_state::set_status_rgb(96, 48, 0);
        Serial.print(F("[ir] rx "));
        Serial.println(device_state::state().last_ir_code);
        receiver().resume();
      }
  #endif
    }

  }  // namespace ir_remote_mod

#endif  // FEATURE_IR_REMOTE
