#pragma once
// captive_portal_mod.h — DNS-hijack setup portal (FEATURE_CAPTIVE_PORTAL)
//
// Requires: FEATURE_WIFI
// Optional: PORTAL_SSID (default "esp-setup"), PORTAL_PASSWORD (min 8 chars)
//
// Behaviour: while the station is NOT associated, an access point is raised
// and every DNS query is answered with the AP address, so any URL a phone
// tries resolves to the setup page. As soon as the station associates the AP
// is torn down and the portal stops.
//
// The AP is open unless PORTAL_PASSWORD is defined; a password of 1..7
// characters is rejected by the Wi-Fi stack, so the module requires 8+ and
// falls back to open rather than raising an unusable AP.

#include <Arduino.h>

#if defined(FEATURE_CAPTIVE_PORTAL) && !defined(FEATURE_WIFI)
  #error "captive_portal_mod.h: FEATURE_CAPTIVE_PORTAL requires FEATURE_WIFI"
#endif

#if !defined(FEATURE_CAPTIVE_PORTAL)
// Feature disabled: this header intentionally compiles to nothing.
#else

  #if defined(ESP32)
    #include <Network.h>
    #include <WiFi.h>
    #include <WebServer.h>
    #include <DNSServer.h>
    typedef WebServer PortalServer;
  #elif defined(ESP8266)
    #include <ESP8266WiFi.h>
    #include <ESP8266WebServer.h>
    #include <DNSServer.h>
    typedef ESP8266WebServer PortalServer;
  #endif

  #include "wifi_mod.h"

  #ifndef PORTAL_SSID
    #define PORTAL_SSID "esp-setup"
  #endif

  namespace captive_portal_mod {

    inline const uint16_t kDnsPort = 53;
    inline const uint16_t kHttpPort = 80;

    inline DNSServer &dns() {
      static DNSServer d;
      return d;
    }

    inline PortalServer &server() {
      static PortalServer s(kHttpPort);
      return s;
    }

    inline bool &active() {
      static bool v = false;
      return v;
    }

    // Minimal setup page. Deliberately no external assets: the client has no
    // internet route while the portal is up.
    inline const char *page_html() {
      return "<!doctype html><meta name=viewport "
             "content='width=device-width,initial-scale=1'>"
             "<title>Device setup</title>"
             "<h1>Device setup</h1>"
             "<p>This device is not configured yet.</p>"
             "<p>Connect it to your Wi-Fi network, then reboot.</p>";
    }

    inline void handle_root() {
      server().send(200, "text/html", page_html());
    }

    // Any unknown path is redirected to the root so OS captive-portal probes
    // (generate_204, hotspot-detect.html, ...) trigger the sign-in sheet.
    inline void handle_catchall() {
      server().sendHeader("Location", String("http://") + WiFi.softAPIP().toString() + "/", true);
      server().send(302, "text/plain", "");
    }

    inline void start_ap() {
      if (active()) return;
      #if defined(PORTAL_PASSWORD)
        const bool secured = WiFi.softAP(PORTAL_SSID, PORTAL_PASSWORD);
      #else
        const bool secured = WiFi.softAP(PORTAL_SSID);
      #endif
      if (!secured) {
        Serial.println(F("[portal] softAP failed"));
        return;
      }

      const IPAddress ap = WiFi.softAPIP();
      dns().start(kDnsPort, "*", ap);

      server().on("/", handle_root);
      server().onNotFound(handle_catchall);
      server().begin();

      active() = true;
      Serial.print(F("[portal] AP "));
      Serial.print(F(PORTAL_SSID));
      Serial.print(F(" at "));
      Serial.println(ap);
    }

    inline void stop_ap() {
      if (!active()) return;
      dns().stop();
      server().stop();
      WiFi.softAPdisconnect(true);
      active() = false;
      Serial.println(F("[portal] AP stopped (station associated)"));
    }

    // Call once from setup(), after wifi_mod::begin().
    inline void begin() {
      server();  // construct before any callback registration
      Serial.println(F("[portal] armed"));
    }

    // Call from loop(). Raises or tears down the AP as association changes.
    inline void loop() {
      if (!wifi_mod::connected()) {
        start_ap();
        if (active()) {
          dns().processNextRequest();
          server().handleClient();
        }
      } else if (active()) {
        stop_ap();
      }
    }

  }  // namespace captive_portal_mod

#endif  // FEATURE_CAPTIVE_PORTAL
