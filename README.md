# EcoFlow — Smart University Waste Management System (SWMS)

> **University Waste Management Competition Project** · **King Salman International University (KSIU)** · **Innovators Support Fund (ISF)**  
> An AI-powered, retrofit **modular smart extension** mounted on top of existing university waste bins, paired with a full campus web platform and an interactive 3D engineering presentation.

---

## Core Idea — Retrofit Extension, Not Replacement

Most smart-bin solutions require universities to discard and replace their entire existing waste-bin infrastructure at high cost. **EcoFlow takes a different approach:**

- **Plug-on Smart Extension:** EcoFlow is designed as a compact, modular **upper sorting head** that mounts directly onto standard university waste bins, converting existing campus bins into intelligent, 4-stream AI-sorted recycling stations.
- **End-to-End Campus Ecosystem:** Beyond hardware sorting, EcoFlow connects every smart bin to a centralized web platform designed to serve **three groups simultaneously**:
  1. **Students & Campus Users:** Enter their University ID on the bin's keypad/LCD, place waste on the sorting plate, earn automatic recycling points, view their recycling history, and compete on the **Campus Leaderboard**.
  2. **Cleaning Workers & Operations Staff:** Monitor real-time fill levels across all 4 internal compartments (`Paper`, `Plastic`, `Metal`, `Other`) via ultrasonic sensors, receive live overflow/offline alerts, and follow an automated **Suggested Collection Order** ranked by fill percentage — saving time, labor, and unnecessary rounds.
  3. **University Administration & Sustainability Teams:** Inspect campus-wide waste composition analytics, track student engagement, export telemetry CSVs, and run a **p-Median Campus Bin Placement Optimizer** with demand heatmaps to place bins scientifically where students actually walk.

---

## Hardware Prototype Showcase

Built and tested on campus with an Arduino Uno, dual MG996R pan-tilt sorting servos, 4x HC-SR04 ultrasonic fill-level sensors, 16x2 I2C LCD, 4x4 keypad, and an overhead USB camera running PyTorch `EfficientNetV2-S` inference.

<p align="center">
  <img src="docs/media/prototype_front.jpg" alt="EcoFlow Hardware Prototype at KSIU" width="46%" />
  &nbsp;
  <img src="docs/media/prototype_setup.jpg" alt="EcoFlow Prototype Setup" width="46%" />
</p>

---

## Web Platform Screenshots (`software/`)

The full Django web platform (`accounts`, `bins`, `waste`, `dashboard`, `placement`, and `hardware` REST API + SSE live stream) powers student gamification, worker operations, and university-wide analytics.

### 1. Landing Page & Student Flow
![EcoFlow Web Platform Landing Page](docs/media/web_landing.png)

### 2. Live Smart Bin Monitoring & Worker Alerts (`/admin-panel/`)
Real-time Server-Sent Events (SSE) dashboard showing all campus bins, 4-compartment fill bars (`Paper`, `Plastic`, `Metal`, `Other`), live telemetry status, active alerts, and recent sorting events.
![EcoFlow Live Smart Bin Monitoring Dashboard](docs/media/web_admin_live.png)

### 3. Campus Bin Placement & Location Intelligence (`/admin-panel/placement/`)
Interactive 2D campus map with a **p-Median Optimization Engine** (calculating optimal bin coordinates and average student walking distance), demand heatmaps, per-location recommendations, and **Suggested Collection Order** for cleaning staff.
![EcoFlow Campus Bin Placement Optimizer](docs/media/web_placement_map.png)

### 4. Waste Composition & AI Confidence Analytics (`/admin-panel/composition/`)
Tracks total sorted items, class breakdown (`Paper`, `Plastic`, `Metal`, `Other`), average AI confidence, uncertain/rejected rates, and dataset vs. live performance metrics.
![EcoFlow Waste Composition Analytics](docs/media/web_composition.png)

### 5. Campus Recycling Leaderboard (`/leaderboard/`)
Gamifies campus sustainability by rewarding verified student recycling sessions with points and rankings.
![EcoFlow Campus Recycling Leaderboard](docs/media/web_leaderboard.png)

---

## 3D Interactive Engineering Presentation (`presentation/`)

A 100% offline **Three.js + GSAP** interactive 3D engineering presentation built for the competition jury — featuring a procedural 3D model of the EcoFlow prototype, live pan-tilt sorting simulation (`S`), X-Ray internal cutaway (`X`), 14 engineering slides, and a Jury Q&A drawer (`Q`).

### Hero 3D View (Slide 1)
![EcoFlow 3D Engineering Presentation Hero](docs/media/presentation_3d_hero.png)

### Internal 3D X-Ray Cutaway (Slide 5)
Exposes the internal LED/webcam assembly, Arduino Uno, pan-tilt sorting plate, dual servos, and 4 internal waste streams.
![EcoFlow 3D X-Ray Cutaway](docs/media/presentation_3d_xray.png)

---

## System Architecture & What We Built

```text
┌───────────────────────────┐      USB Serial (9600 baud)      ┌───────────────────────────────────────┐
│   EcoFlow Bin Extension   │ ◄──────────────────────────────► │   Real-Time AI CV Bridge (PyTorch)    │
│  • Arduino Uno            │   USER,<id> / AI_DONE / DIST     │  • EfficientNetV2-S (CUDA, 97.35% val)│
│  • 16x2 I2C LCD + Keypad  │   Commands: 'a','b','c','d','r'  │  • CIE Lab circular-ROI presence      │
│  • 2x MG996R Pan-Tilt     │                                  │  • Tight single-object bbox cropping  │
│  • 4x HC-SR04 Ultrasonic  │                                  │  • 5-frame burst + H-flip TTA         │
└───────────────────────────┘                                  │  • Explicit finite state machine      │
                                                               └──────────────────┬────────────────────┘
                                                                                  │ REST API + Live Sync
                                                                                  ▼
                                                               ┌───────────────────────────────────────┐
                                                               │     EcoFlow Campus Web Platform       │
                                                               │  • Django Backend + Live SSE Stream   │
                                                               │  • Student Points & Leaderboard       │
                                                               │  • Worker Fill-Level Alerts & Routes  │
                                                               │  • Campus p-Median Bin Optimizer      │
                                                               └───────────────────────────────────────┘
```

### Key Engineering Highlights

| Module | Directory | What We Built |
| --- | --- | --- |
| **Embedded Firmware** | `arduino/` | Arduino Uno firmware (`waste_sorter_session_v2.ino`) implementing 1° `moveSlow()` stepping for MG996R high-torque servos (preventing stalling/jitter), 4-sensor ultrasonic polling (`DIST,d1,d2,d3,d4`), I2C LCD feedback, and 4x4 keypad User ID entry. |
| **Computer Vision & AI** | `hardware_cv/` | `EfficientNetV2-S` 4-class classifier (`paper`, `plastic`, `metal`, `other`) achieving **97.35% validation accuracy**. Includes CIE Lab presence detection with AWB/exposure drift & LED glare immunity, tight single-object bounding-box localization (isolating the waste object from the red sorting plate), 5-frame burst inference with 2x horizontal-flip TTA, explicit state machine (`IDLE → OBJECT_DETECTED → CLASSIFY → SORT → WAIT_CLEAR`), automatic external USB camera selection, offline spooling, and **26 automated unit tests**. |
| **Campus Web Platform** | `software/` | Full Django application with user accounts, student dashboards, campus leaderboard, admin live monitoring (SSE), worker alerts, waste composition analytics, CSV exports, hardware telemetry REST API, and an interactive **p-Median campus bin placement optimizer**. |
| **3D Presentation** | `presentation/` | Offline Three.js (`r187`) + GSAP interactive 3D presentation with simulated pan-tilt sorting, X-Ray cutaway mode, and full keyboard/clicker navigation. |

### Sorting Mapping (AI ↔ Arduino ↔ Sensors)

| Waste Class | Serial Command | Bottom / Top Servo Combo | Ultrasonic Sensor |
| --- | :---: | :---: | :---: |
| **Paper** | `a` | `(0°, 0°)` | Sensor 1 |
| **Plastic** | `b` | `(90°, 180°)` | Sensor 2 |
| **Metal** | `c` | `(0°, 180°)` | Sensor 3 |
| **Other** | `d` | `(90°, 0°)` | Sensor 4 |

---

## Repository Structure

```text
EcoFlow-Smart-Waste-Management/
├── arduino/                  # Arduino Uno firmware (MG996R moveSlow + 4x HC-SR04 + LCD/Keypad)
├── hardware_cv/              # PyTorch AI inference, presence detection, state machine, local monitor & 26 unit tests
├── software/                 # Full Django campus web platform (accounts, bins, waste, dashboard, placement, API)
├── presentation/             # Offline 3D interactive engineering presentation (Three.js + GSAP)
├── docs/media/               # Hardware prototype photos & application screenshots
├── run_ecoflow.bat           # One-click Windows launcher for AI + Arduino + local 4-bin monitor
└── .env.example              # Environment configuration template
```

---

## Quick Start

### 1. Run the Full Django Campus Web Platform
```bash
cd software
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python seed_placement_demo.py
python manage.py runserver
```
Open `http://127.0.0.1:8000` in your browser.

### 2. Run the 3D Interactive Engineering Presentation
Open `presentation/index.html` directly in Chrome/Edge, or run a local static server:
```bash
cd presentation
python -m http.server 8090
```
Open `http://127.0.0.1:8090` (press `F` for fullscreen, `X` for 3D X-Ray cutaway, `S` for simulated sorting).

### 3. Run the AI Computer Vision + Arduino Hardware Bridge
1. Flash `arduino/waste_sorter_session_v2.ino` to your Arduino Uno via Arduino IDE.
2. Place your trained `EfficientNetV2-S` checkpoint at `hardware_cv/models/best_model.pt`.
3. Install CV dependencies and run:
```bash
cd hardware_cv
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python scripts/ecoflow_bridge.py --port auto --camera auto --web-port 8000
```
*(Or double-click `run_ecoflow.bat` on Windows. Pass `--django` to forward live telemetry directly into the Django platform.)*

### 4. Run Automated CV Unit Tests
```bash
python -m unittest discover -s hardware_cv/tests -v
```

---

## Team & Contributors

Built with passion by students at **King Salman International University (KSIU)** for the **University Waste Management Competition**:

- **Abdo ([@temsah-dev](https://github.com/temsah-dev))** — `temsah.dev@gmail.com` · King Salman International University (KSIU)
- **Radwa ([@radwa-0001](https://github.com/radwa-0001))** · King Salman International University (KSIU)

---

*EcoFlow — Turning existing university waste bins into smart, connected recycling infrastructure.*
