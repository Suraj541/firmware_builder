# ⚡ ESP Firmware Builder

A web-based custom firmware generator and browser USB flasher for **ESP32** and **ESP8266** microcontrollers. Select your target board, toggle modular features, validate GPIO pin safety, compile `.bin` binaries on demand, and flash directly from your browser—zero local IDE setup required.

---

## ✨ Features

- **Modular Feature Selection:** Toggle Wi-Fi Station Manager, MQTT Telemetry, DHT22 Temp/Humidity, Relay Output, SSD1306 OLED Display, and ArduinoOTA updates.
- **Hardware Pin Guardrails:** Blocks boot-sensitive strapping pins (`GPIO 0, 2, 12, 15`), restricts input-only pins (`GPIO 34–39`) from output peripherals, and prevents duplicate pin assignments.
- **Native On-Demand Compilation:** Compiles isolated C++ firmware binaries via **PlatformIO Core CLI** and **FastAPI** without Docker overhead.
- **One-Click Browser USB Flashing:** Powered by **ESP Web Tools** (Web Serial API) to flash compiled `.bin` files directly from Chrome or Edge.

---

## 🏗️ Architecture

```text
[Next.js Frontend] ──(JSON Config)──► [FastAPI Backend] ──► [PlatformIO CLI]
        ▲                                                          │
        └──────────(Manifest + .bin via ESP Web Tools)─────────────┘
```

| Directory | Description |
| :--- | :--- |
| `frontend/` | Next.js + Tailwind CSS UI, GPIO pin validator, and browser USB flasher |
| `backend/` | FastAPI build server, input sanitizer, and PlatformIO compiler worker |
| `firmware_core/` | Decoupled `#ifdef` C++ driver modules for ESP32 & ESP8266 |
| `features_catalog.json` | Single source of truth for board pinouts, feature flags, and library dependencies |

---

## 🚀 Quick Start (Windows)

### 1. Prerequisites
- **Python 3.11+** & **Node.js 20+ LTS**
- **USB-to-Serial Drivers:** Install **CP210x** or **CH340** Windows drivers so Chrome/Edge detects your ESP board's COM port.

### 2. Start the Backend Compiler
```powershell
cd backend
pip install fastapi uvicorn pydantic platformio
uvicorn compiler:app --reload --port 8000
```

### 3. Start the Frontend Dashboard
```powershell
cd frontend
npm install
npm run dev
```

Open **`http://localhost:3000`** in **Google Chrome** or **Microsoft Edge**, select your features, click **Build Firmware**, and flash over USB.

---

## 📄 License

MIT License — free to modify and extend with custom sensors and board definitions.
