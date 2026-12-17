# ? ESP Firmware Builder

![ESP32 & ESP8266](https://shields.io)
![FastAPI](https://shields.io)
![Next.js](https://shields.io)

<<<<<<< HEAD
## Features
- **Modular Feature Selection:** Toggle Wi-Fi, MQTT, DHT22, Relay, OLED, and OTA updates.
- **Hardware Safety Validation:** Blocks ESP32/ESP8266 strapping pins (GPIO 0, 2, 12, 15) and input-only pins (GPIO 34â€“39) for outputs.
- **Native Cloud Compilation:** Uses FastAPI + PlatformIO Core CLI to compile custom .bin binaries on demand.
- **Browser USB Flashing:** Flash compiled firmware directly from Chrome/Edge via **ESP Web Tools** (Web Serial API).

## Project Structure
frontend/ â€” Next.js + Tailwind CSS + ESP Web Tools UI
backend/ â€” FastAPI + PlatformIO native compiler service
firmware_core/ â€” Modular #ifdef C++ firmware templates
features_catalog.json â€” Board pinouts, feature flags, and library dependencies
=======
A web-based custom firmware generator and browser USB flasher for **ESP32** and **ESP8266** microcontrollers. Select your target board, toggle modular features, validate GPIO pin safety, compile .bin binaries on demand, and flash directly from your browser—zero local IDE setup required for end users.

---

## ? Key Features

- **?? Modular Feature Matrix:** Pick and combine Wi-Fi Station Manager, MQTT Telemetry, DHT22 Temp/Humidity, Relay Control, SSD1306 OLED Display, and ArduinoOTA updates.
- **??? Hardware Pin Guardrails:** Automatically blocks boot-sensitive strapping pins (GPIO 0, 2, 12, 15), restricts input-only pins (GPIO 34–39) from output peripherals, and prevents pin collisions.
- **?? Native On-Demand Compilation:** Compiles isolated C++ firmware binaries via **PlatformIO Core CLI** and **FastAPI** without heavy container overhead.
- **?? One-Click Browser USB Flashing:** Powered by **ESP Web Tools** (Web Serial API) so users can flash compiled .bin files straight from Chrome or Edge.

---

## ??? Architecture

`	ext
[Next.js Frontend] --(JSON Config)--? [FastAPI Backend] --? [PlatformIO CLI]
        ?                                                          ¦
        +----------(Manifest + .bin via ESP Web Tools)-------------+
`

| Directory | Purpose |
| :--- | :--- |
| rontend/ | Next.js + Tailwind CSS UI, GPIO validator, and <esp-web-install-button> flasher |
| ackend/ | FastAPI build server, input sanitizer, and PlatformIO compiler worker |
| irmware_core/ | Decoupled #ifdef C++ driver modules for ESP32 & ESP8266 |
| eatures_catalog.json | Single source of truth for board pinouts, feature flags, and library dependencies |

---

## ?? Quick Start (Windows)

### 1. Prerequisites
- **Python 3.11+** & **Node.js 20+ LTS**
- **USB-to-Serial Drivers:** Install [CP210x](https://silabs.com) or [CH340](https://wch-ic.com) drivers so Chrome/Edge detects your ESP board.

### 2. Start the Backend Compiler
`powershell
cd backend
pip install fastapi uvicorn pydantic platformio
uvicorn compiler:app --reload --port 8000
`

### 3. Start the Frontend Dashboard
`powershell
cd frontend
npm install
npm run dev
`
Open **http://localhost:3000** in **Google Chrome** or **Microsoft Edge**, configure your firmware, click **Build Firmware**, and flash over USB.

---

## ?? License
MIT License — free to modify and extend with custom sensors and board definitions.
>>>>>>> 0c731a6 (docs: polish README with badges, architecture, and setup guide)
