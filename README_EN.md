# GeminiQuotaHUD

[![Release](https://img.shields.io/github/v/release/fi4h/GeminiQuotaHUD?style=flat-square&color=3b82f6)](https://github.com/fi4h/GeminiQuotaHUD/releases/latest) [![Downloads](https://img.shields.io/github/downloads/fi4h/GeminiQuotaHUD/total?style=flat-square&color=10b981)](https://github.com/fi4h/GeminiQuotaHUD/releases) [![License](https://img.shields.io/github/license/fi4h/GeminiQuotaHUD?style=flat-square&color=f59e0b)](LICENSE) ![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows) ![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)

[简体中文](README.md) | **English**

A lightweight, fully local Windows desktop overlay for real-time monitoring of **Antigravity IDE** model quota pools and **Gemini Web PRO** official usage — with built-in proxy latency testing, exit-IP geolocation alerting, a 24-hour quota trend chart, and a lightweight hardware status bar.

> **Note on UI language:** The current client interface is in Simplified Chinese. If you'd like an English UI (i18n support), feel free to open an Issue — feedback is very welcome!

## Features

- **Dual-source quota monitoring (IDE & web)**
  - Automatically detects the locally running Antigravity IDE Language Server and performs read-only queries of each model pool's (5h / Weekly) remaining ratio, reset countdown, hourly burn rate, and estimated time to exhaustion (ETA).
  - Works with a built-in auto-generated Tampermonkey userscript to securely sync the official "current usage" and "weekly limit" from `gemini.google.com/usage`.
- **Independent proxy latency testing & exit-IP geolocation alerts**
  - Supports HTTP / SOCKS5 proxy configuration (enforces `trust_env=False`, immune to system-level proxy environment variables). Measures real-time latency against Google's `generate_204` endpoint.
  - Automatically detects the active Clash / Mihomo outbound node and periodically verifies the real exit-IP geolocation; highlights the title bar and tooltip in red when a restricted region is detected.
- **Transparent glowing ring system tray icon**
  - Natively rendered, transparent-background four-state glowing progress ring (green / yellow / red / gray). Supports freely switching the tray progress source (web current remaining, IDE lowest remaining, IDE Gemini 5h, IDE Claude/GPT 5h).
- **Polished desktop interaction**
  - **Collapsed mini-bar:** One click to fold the HUD into a compact single-line status strip.
  - **Edge auto-hide:** Snapping to the top or right screen edge collapses the window to a 6 px sliver; hover to slide it back out.
  - **Live opacity control:** Scroll the mouse wheel on the title bar or mini-bar, or drag the settings panel slider, to preview opacity anywhere from 30%–100% in real time.
  - **Global hotkey & smart avoidance:** Default `Alt+J` to globally show/hide the HUD; supports click-through mode and auto-hide when a fullscreen game or video is in the foreground.
- **24-hour trend chart & dual-row hardware status bar**
  - A 24h quota change line chart rendered with PySide6 `QPainter` (anti-aliased), with a hover crosshair for precise readings.
  - Optionally enable a dual-row hardware status bar showing CPU usage, NVIDIA GPU temperature / VRAM / power draw, and the status of local LLM servers (Ollama / KoboldCpp / LM Studio).
- **Smart alerts & startup launch**
  - Low-watermark alerts, 5h quota refill & upcoming-reset countdown notifications with Windows toast sounds. Supports writing to `HKCU` registry for Windows startup launch (no administrator privileges required).

## Screenshots

|           Main HUD & Mini-bar            |          24h Quota Trend Chart           |            Settings Panel            |
| :--------------------------------------: | :--------------------------------------: | :----------------------------------: |
| ![Main HUD](docs/screenshots/hud_main.png) | ![Trend Chart](docs/screenshots/chart_24h.png) | ![Settings](docs/screenshots/settings.png) |

## Quick Start (Portable / No-Install)

1. Download `GeminiQuotaHUD_win64.zip` from the GitHub [Releases](https://github.com/fi4h/GeminiQuotaHUD/releases/latest) page. Extract the **complete folder** inside the archive to a dedicated, writable directory, then open the extracted `GeminiQuotaHUD` folder and double-click `GeminiQuotaHUD.exe` to launch. (**Important: do not move `GeminiQuotaHUD.exe` out of the `_internal` sibling folder** — all runtime files are generated alongside the `.exe` for a fully portable setup.)
2. On first launch, the following files are created automatically in the same directory as `GeminiQuotaHUD.exe`:
   - `config.json` (auto-generated with a fresh random `local_token`)
   - `history.db` (local SQLite database for quota history)
   - `userscript/gemini_tracker.user.js` (a Tampermonkey userscript pre-filled with your local port and token)
3. Install the **Tampermonkey** browser extension, right-click the system tray icon and choose **"📜 Export / View Userscript"** (or open `userscript/gemini_tracker.user.js` directly), then import and enable the script.
4. Open or refresh [https://gemini.google.com/usage](https://gemini.google.com/usage). When the `🟢 Synced to HUD` pill appears in the bottom-right corner, the web quota sync is active.
5. Right-click the tray icon or click the `⚙` button at the top of the HUD to configure the proxy, tray source, global hotkey, hardware bar, and **"Launch on Windows startup"**.

## Running from Source & Building

### Requirements

- Windows 10 / 11
- Python 3.11+ (3.12+ recommended)

### Run from Source

```bash
git clone https://github.com/fi4h/GeminiQuotaHUD.git
cd GeminiQuotaHUD
pip install -r requirements.txt
python main.py
```

To run without a console window:

```bash
pythonw main.py
```

### One-command Portable Build & Release Archive

```bash
pip install -r requirements.txt
pip install pyinstaller
build.bat
```

After the build completes, the portable executable is available at `dist\GeminiQuotaHUD\GeminiQuotaHUD.exe`, and a release-ready archive `dist\GeminiQuotaHUD_win64.zip` is generated automatically for direct upload to Releases.

## A Note on Antivirus False Positives

- **Why false positives may occur:** This tool is fully open-source and runs entirely locally — it never touches account credentials or sensitive browser data. Because it is an independent open-source project without a commercial code-signing certificate, and because it uses **Win32 global hotkey registration** (`RegisterHotKey`) and an optional **startup registry entry** (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`), some antivirus products (Windows Defender, Kaspersky, etc.) may flag PyInstaller-packaged executables with heuristic alerts.
- **Recommended approaches:**
  1. **Add an exclusion / trusted app:** In your antivirus settings, add the extracted `GeminiQuotaHUD` program directory to the exclusion or trusted-applications list before running.
  2. **Build it yourself:** You are welcome to review the source code directly, clone the repo, install dependencies, and run `build.bat` to compile your own local binary.

## Privacy & Security

- **Local-only storage, zero telemetry:** `config.json`, `history.db`, and the exported userscript are all stored in the same directory as the executable. No conversation content, account credentials, or quota history is ever collected or transmitted to any third party.
- **Loopback-only auth isolation:** The built-in local HTTP receiver binds exclusively to `127.0.0.1`. On the first clean launch, a 32-character random `local_token` is generated via `secrets.token_hex(16)`, and every data-write endpoint enforces the `X-HUD-Token` request header.
- **Read-only probing & explicit direct connections:** Antigravity IDE queries are made exclusively through read-only local Connect-RPC calls. Cache management only performs size inspection and opens the directory in Explorer — it never automatically deletes or modifies user files. Proxy latency and exit-IP geolocation checks are made infrequently, on demand, and only when a local proxy is enabled.

## License

This project is released under the [MIT License](LICENSE).
