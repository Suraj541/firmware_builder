# ESP Firmware Builder

Web-based custom firmware generator and browser USB flasher for **ESP32** and **ESP8266** microcontrollers.

## Features
- **Modular Feature Selection:** Toggle Wi-Fi, MQTT, DHT22, Relay, OLED, and OTA updates.
- **Hardware Safety Validation:** Blocks ESP32/ESP8266 strapping pins (GPIO 0, 2, 12, 15) and input-only pins (GPIO 34–39) for outputs.
- **Native Cloud Compilation:** Uses FastAPI + PlatformIO Core CLI to compile custom .bin binaries on demand.
- **Browser USB Flashing:** Flash compiled firmware directly from Chrome/Edge via **ESP Web Tools** (Web Serial API).

## Project Structure
- frontend/ — Next.js + Tailwind CSS + ESP Web Tools UI
- backend/ — FastAPI + PlatformIO native compiler service
- firmware_core/ — Modular #ifdef C++ firmware templates
- features_catalog.json — Board pinouts, feature flags, and library dependencies
