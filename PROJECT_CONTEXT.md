# PROJECT_CONTEXT — LightControl

## Purpose
Standalone local Windows desktop app to control **Robobloq / QuikLight / DX Light USB-HID RGB LED strips (`VID 1A86 : PID FE07`)** without vendor software, cloud accounts, or telemetry.

## Architecture
- **Optional device sync (`pc_sync.py`):** One worker sends a shared solid color, pulse, two-color fade or rainbow at up to 20 Hz. Solid and rainbow also offer WASAPI brightness modulation. Existing settings default to rainbow and preserve `sync_music`. iCUE targets only Lighting Node CORE and Vengeance RGB Pro, excluding the Corsair headset. G HUB uses a combined RGB and per-key mask (6) for all compatible devices, tested with G713, G502 and POWERPLAY. Lock, suspend, exit and disabling sync release control. Sync settings are global. Monitor participation is session-only and resets on mode or profile selection.
- **Entry & UI Host (`main.py`):** Local loopback HTTP/JSON server (`127.0.0.1:47821`) + embedded native Windows WebView2 window (`pywebview`) with dedicated `AppUserModelID`, dark titlebar, single-instance focus, and Windows shortcut/autostart helpers.
- **UI (`ui/index.html`):** Self-contained dark UI (no build step, no external CDNs) with live 3-side monitor preview, profile bar, Warm White/Kelvin controls, circular Rainbow, Ambilight, Music Sync, and Setup/Security.
- **HID Driver (`hid_controller.py`):** Pure Win32 `ctypes` (`setupapi.dll`, `hid.dll`, `kernel32.dll`) talking to vendor usage page `0xFF00` / usage `0x0001` (`MI_00`), avoiding the controller's `MI_01` keyboard interface. Implements `RB` commands (including `0x93 [0x00]` to disable the built-in URL-typing keyboard feature) and `SC` per-LED streaming with minimum-squared-error range compression capped at `MAX_SC_RANGES = 32` (controller hardware buffer limit is ~34 segments / 3 HID reports).
- **Lighting Engine (`effects_engine.py`):** 30 FPS background thread driving Warm White (calibrated for WS2812 RGB white point `4000K ≈ (255, 168, 84)`), Circular Rainbow, 3-side Ambilight, Music Sync, and RGB calibration.
- **Ambilight (`screen_capture.py`):** Pure Win32 GDI `CreateDCW("DISPLAY")` + `HALFTONE` downscaling (`64×36`), overlapping area sampling, 1D spatial smoothing, soft-knee black suppression, luminance-gated saturation, and RGB-LED white-balance (`R=1.00, G=0.68, B=0.35`).
- **Audio (`audio_capture.py`):** Pure Win32 WASAPI Loopback (`ole32` COM `IAudioClient` + `IAudioCaptureClient`) with 3-band Bass/Mid/Treble + beat detection and auto-gain control.
- **Tray, Lock & Shutdown (`tray_icon.py`):** Pure Win32 `Shell_NotifyIconW` with dynamic profile switching, `WTSRegisterSessionNotification` (`Win+L` auto-off/on), and synchronous Windows shutdown/sleep handling (`WM_QUERYENDSESSION`, `WM_ENDSESSION`, `WM_POWERBROADCAST` with early `SetProcessShutdownParameters(0x3FF, 0)`). By default, LEDs turn off on PC shutdown/sleep (`auto_off_on_shutdown=True`) and stay on when closing the app normally (`auto_off_on_exit=False`).
- **Config (`config.py`):** Local JSON persistence with named profiles. Saves use the loaded file path. On write failure, the UI shows unsaved session changes and offers a retry.
- **Windows ZIP (`build_portable.py`):** PyInstaller bundles Python and UI resources in `dist/LightControl-portable.zip`. WebView2 Runtime is required. Settings and WebView cache live next to the executable. Shortcuts launch the EXE directly.
- **Icons (`icon_gen.py`):** Pure-Python multi-resolution `.ico` + `.png` generator (`zlib`/`struct`, no Pillow).

## Key Constraints & Invariants
- Never bind the local HTTP server to anything other than `127.0.0.1`, and enforce strict `Host`, `Origin`, `Referer`, and `Sec-Fetch-Site` validation on requests (blocks DNS rebinding and cross-site CSRF).
- Never exceed `MAX_SC_RANGES = 32` in `SC` frames (exceeding ~34 causes silent frame drops on `1A86:FE07` FW `1.9.4`).
- Never send hardware brightness `0` via `RB 0x87`/`0x88` (some firmwares interpret `0` as maximum brightness).
- Never commit `settings.json`, `.webview_cache/`, or `.lnk` files.
