#pragma once
// web_file_portal_mod.h -- Built-in Web Dashboard, Setup Portal & LittleFS Manager
// (FEATURE_WEB_PORTAL)
//
// Optional: WEB_PORTAL_PORT     (default 80, or 8080 if FEATURE_CAPTIVE_PORTAL also enabled)
//           WEB_PORTAL_AP_SSID  (default "ESP-Studio-Portal")
//           WEB_PORTAL_AP_PASS  (optional WPA2 passphrase, min 8 chars)
//
// Endpoints exposed:
//   GET  /                    -> Responsive browser dashboard + LittleFS UI + Wi-Fi setup
//   GET  /api/status          -> JSON DeviceState + heap + LittleFS storage stats
//   GET  /api/files           -> JSON list of files in LittleFS /
//   GET  /api/files/download  -> Download ?path=/filename
//   POST /api/files/upload    -> Multipart upload to LittleFS
//   POST /api/files/delete    -> Delete ?path=/filename
//   POST /api/wifi            -> Configure STA credentials at runtime

#include <Arduino.h>
#include "device_state.h"

#if defined(FEATURE_WEB_PORTAL) && defined(CONFIG_IDF_TARGET_ESP32P4)
  #error "web_file_portal_mod.h: requires integrated Wi-Fi / TCP stack"
#endif

#if !defined(FEATURE_WEB_PORTAL)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <Network.h>
    #include <WiFi.h>
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
  #endif

  #include <FS.h>
  #include <LittleFS.h>
  #include <ESPAsyncWebServer.h>
  #include <stdio.h>

  #ifndef WEB_PORTAL_PORT
    #ifdef FEATURE_CAPTIVE_PORTAL
      #define WEB_PORTAL_PORT 8080
    #else
      #define WEB_PORTAL_PORT 80
    #endif
  #endif
  #ifndef WEB_PORTAL_AP_SSID
    #define WEB_PORTAL_AP_SSID "ESP-Studio-Portal"
  #endif

  namespace web_file_portal_mod {

    inline AsyncWebServer &server() {
      static AsyncWebServer srv(WEB_PORTAL_PORT);
      return srv;
    }

    inline bool &ready() {
      static bool v = false;
      return v;
    }

    inline bool &fs_format_attempted() {
      static bool v = false;
      return v;
    }

    inline bool &ap_started() {
      static bool v = false;
      return v;
    }

    inline unsigned long &start_ms() {
      static unsigned long v = 0;
      return v;
    }

    inline fs::File &upload_file() {
      static fs::File f;
      return f;
    }

    inline bool mount_fs(bool format_on_fail) {
  #if defined(ESP8266)
      (void)format_on_fail;
      return LittleFS.begin();
  #else
      return LittleFS.begin(format_on_fail);
  #endif
    }

    inline bool sanitize_fs_path(const String &raw, String &out) {
      String p = raw;
      p.trim();
      if (p.length() == 0 || p.length() > 30) return false;
      if (p.indexOf("..") >= 0 || p.indexOf('\\') >= 0) return false;
      if (!p.startsWith("/")) p = "/" + p;
      // Reject directory subpaths/control chars for flat safe file manager.
      for (size_t i = 1; i < p.length(); ++i) {
        char c = p[i];
        if (c < 0x20 || c == '/') return false;
      }
      out = p;
      return true;
    }

    inline String escape_json(const char *src) {
      String out;
      if (!src) return out;
      for (size_t i = 0; src[i] != '\0'; ++i) {
        char c = src[i];
        if (c == '"' || c == '\\') out += '\\';
        out += (c < 0x20) ? ' ' : c;
      }
      return out;
    }

    inline const char *dashboard_html() {
      return R"rawliteral(<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ESP Studio Portal</title>
<style>body{font-family:system-ui,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:16px}h1{font-size:1.2rem;color:#38bdf8}.card{background:#111827;border:1px solid #1e293b;border-radius:10px;padding:14px;margin-bottom:14px}button,input{padding:6px 10px;border-radius:6px;border:1px solid #334155;background:#0f172a;color:#e2e8f0}button{background:#0284c7;border:none;cursor:pointer}pre{white-space:pre-wrap;font-size:.85rem;color:#94a3b8}</style>
</head><body><h1>ESP Firmware Studio Portal</h1>
<div class="card"><strong>Device Status</strong><pre id="st">Loading...</pre></div>
<div class="card"><strong>LittleFS File Manager</strong>
<form method="POST" action="/api/files/upload" enctype="multipart/form-data" style="margin:8px 0">
<input type="file" name="file" required> <button type="submit">Upload</button></form>
<div id="fl"></div></div>
<div class="card"><strong>Wi-Fi Setup</strong>
<form method="POST" action="/api/wifi"><input name="ssid" placeholder="SSID" required> <input name="pass" type="password" placeholder="Password"> <button type="submit">Connect</button></form></div>
<script>
async function refresh(){
  const s=await (await fetch('/api/status')).json();
  document.getElementById('st').textContent=JSON.stringify(s,null,2);
  const f=await (await fetch('/api/files')).json();
  document.getElementById('fl').innerHTML=f.files.map(x=>'<div>'+x.name+' ('+x.size+'B) <a href="/api/files/download?path='+encodeURIComponent(x.name)+'">DL</a></div>').join('')||'No files';
}
refresh();setInterval(refresh,4000);
</script></body></html>)rawliteral";
    }

    inline void register_routes() {
      AsyncWebServer &srv = server();

      srv.on("/", AsyncWebRequestMethod::HTTP_GET, [](AsyncWebServerRequest *req) {
        req->send(200, "text/html", dashboard_html());
      });

      srv.on("/api/status", AsyncWebRequestMethod::HTTP_GET, [](AsyncWebServerRequest *req) {
        const device_state::DeviceState &st = device_state::state();
        size_t fs_total = 0;
        size_t fs_used = 0;
  #if defined(ESP32)
        if (st.littlefs_ready) {
          fs_total = LittleFS.totalBytes();
          fs_used = LittleFS.usedBytes();
        }
  #endif
        char body[384];
        snprintf(
            body,
            sizeof(body),
            "{\"board\":\"%s\",\"heap\":%lu,\"uptime_s\":%lu,\"bat_mv\":%ld,"
            "\"wifi_ap\":%u,\"ble_dev\":%u,\"espnow_rx\":%lu,\"lora_rx\":%lu,"
            "\"ir\":\"%s\",\"fs_ready\":%s,\"fs_used\":%lu,\"fs_total\":%lu}",
            escape_json(st.board_name).c_str(),
            static_cast<unsigned long>(ESP.getFreeHeap()),
            static_cast<unsigned long>(millis() / 1000UL),
            static_cast<long>(st.battery_mv),
            static_cast<unsigned>(st.wifi_ap_count),
            static_cast<unsigned>(st.ble_device_count),
            static_cast<unsigned long>(st.espnow_rx_count),
            static_cast<unsigned long>(st.lora_rx_count),
            escape_json(st.last_ir_code).c_str(),
            st.littlefs_ready ? "true" : "false",
            static_cast<unsigned long>(fs_used),
            static_cast<unsigned long>(fs_total)
        );
        req->send(200, "application/json", body);
      });

      srv.on("/api/files", AsyncWebRequestMethod::HTTP_GET, [](AsyncWebServerRequest *req) {
        if (!device_state::state().littlefs_ready) {
          req->send(200, "application/json", "{\"files\":[],\"mounted\":false}");
          return;
        }
        String out = "{\"mounted\":true,\"files\":[";
        fs::File root = LittleFS.open("/", "r");
        bool first = true;
        if (root && root.isDirectory()) {
          fs::File entry = root.openNextFile();
          while (entry) {
            if (!entry.isDirectory()) {
              if (!first) out += ",";
              first = false;
              String name = entry.name();
              if (!name.startsWith("/")) name = "/" + name;
              out += "{\"name\":\"" + escape_json(name.c_str()) + "\",\"size\":" +
                     String(static_cast<unsigned long>(entry.size())) + "}";
            }
            entry.close();
            entry = root.openNextFile();
          }
          root.close();
        }
        out += "]}";
        req->send(200, "application/json", out);
      });

      srv.on("/api/files/download", AsyncWebRequestMethod::HTTP_GET, [](AsyncWebServerRequest *req) {
        if (!device_state::state().littlefs_ready || !req->hasParam("path")) {
          req->send(400, "text/plain", "missing path or storage unmounted");
          return;
        }
        String safe_path;
        if (!sanitize_fs_path(req->getParam("path")->value(), safe_path) || !LittleFS.exists(safe_path)) {
          req->send(404, "text/plain", "not found");
          return;
        }
        req->send(LittleFS, safe_path, "application/octet-stream", true);
      });

      srv.on("/api/files/delete", AsyncWebRequestMethod::HTTP_POST, [](AsyncWebServerRequest *req) {
        String raw = req->hasParam("path") ? req->getParam("path")->value()
                   : (req->hasParam("path", true) ? req->getParam("path", true)->value() : String());
        String safe_path;
        if (!device_state::state().littlefs_ready || !sanitize_fs_path(raw, safe_path)) {
          req->send(400, "text/plain", "invalid path");
          return;
        }
        bool ok = LittleFS.remove(safe_path);
        req->send(ok ? 200 : 404, "application/json", ok ? "{\"deleted\":true}" : "{\"deleted\":false}");
      });

      srv.on(
          "/api/files/upload",
          AsyncWebRequestMethod::HTTP_POST,
          [](AsyncWebServerRequest *req) { req->redirect("/"); },
          [](AsyncWebServerRequest *req, const String &filename, size_t index, uint8_t *data, size_t len, bool final) {
            (void)req;
            if (!device_state::state().littlefs_ready) return;
            if (index == 0) {
              String safe_path;
              if (!sanitize_fs_path(filename, safe_path)) return;
              upload_file() = LittleFS.open(safe_path, "w");
            }
            if (upload_file() && len > 0) {
              upload_file().write(data, len);
            }
            if (final && upload_file()) {
              upload_file().close();
            }
          }
      );

      srv.on("/api/wifi", AsyncWebRequestMethod::HTTP_POST, [](AsyncWebServerRequest *req) {
        String ssid = req->hasParam("ssid", true) ? req->getParam("ssid", true)->value() : String();
        String pass = req->hasParam("pass", true) ? req->getParam("pass", true)->value() : String();
        ssid.trim();
        if (ssid.length() == 0 || ssid.length() > 32) {
          req->send(400, "text/plain", "invalid ssid");
          return;
        }
        WiFi.enableSTA(true);
        WiFi.begin(ssid.c_str(), pass.c_str());
        req->send(200, "application/json", "{\"connecting\":true}");
      });
    }

    inline void begin() {
  #if !defined(FEATURE_WIFI) && !defined(FEATURE_ESPNOW) && !defined(FEATURE_ESPNOW_MESH)
      WiFi.mode(WIFI_AP);
    #ifdef WEB_PORTAL_AP_PASS
      WiFi.softAP(WEB_PORTAL_AP_SSID, WEB_PORTAL_AP_PASS);
    #else
      WiFi.softAP(WEB_PORTAL_AP_SSID);
    #endif
      ap_started() = true;
  #endif

      // Non-destructive fast mount during setup(); unformatted flash formats
      // cleanly on the first loop() tick so QEMU/boot timing is unaffected.
      device_state::state().littlefs_ready = mount_fs(false);

      register_routes();
      server().begin();
      device_state::state().web_portal_active = true;
      ready() = true;
      start_ms() = millis();
      Serial.print(F("[portal] AsyncWebServer port="));
      Serial.print(WEB_PORTAL_PORT);
      Serial.print(F(" LittleFS="));
      Serial.println(device_state::state().littlefs_ready ? F("mounted") : F("deferred"));
    }

    inline void loop() {
      if (!ready()) return;

      device_state::DeviceState &st = device_state::state();
      if (!st.littlefs_ready && !fs_format_attempted() && (millis() - start_ms() >= 250UL)) {
        fs_format_attempted() = true;
        st.littlefs_ready = mount_fs(true);
        Serial.print(F("[portal] LittleFS init="));
        Serial.println(st.littlefs_ready ? F("ready") : F("unavailable"));
      }

      if (WiFi.status() == WL_CONNECTED) {
        st.wifi_connected = true;
        st.wifi_rssi = WiFi.RSSI();
        device_state::copy_str(st.wifi_ip, sizeof(st.wifi_ip), WiFi.localIP().toString().c_str());
      } else {
        st.wifi_connected = false;
  #if !defined(FEATURE_CAPTIVE_PORTAL)
        if (!ap_started() && (millis() - start_ms() >= 10000UL)) {
          WiFi.enableAP(true);
    #ifdef WEB_PORTAL_AP_PASS
          WiFi.softAP(WEB_PORTAL_AP_SSID, WEB_PORTAL_AP_PASS);
    #else
          WiFi.softAP(WEB_PORTAL_AP_SSID);
    #endif
          ap_started() = true;
          Serial.print(F("[portal] fallback AP started ssid="));
          Serial.println(F(WEB_PORTAL_AP_SSID));
        }
  #endif
      }
    }

  }  // namespace web_file_portal_mod

#endif  // FEATURE_WEB_PORTAL
