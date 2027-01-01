"""Temporary lighting control through iCUE and G HUB. Only the worker calls SDKs."""
from __future__ import annotations

import colorsys
import ctypes
import math
import os
import threading
import time
from contextlib import suppress
from pathlib import Path


class Corsair:
    def __init__(self):
        import cuesdk as cue

        self.cue = cue
        self.sdk = cue.CueSdk()
        self.connected = threading.Event()
        self.targets = {}
        self.scan_at = 0.0

        def changed(event):
            if event.state == cue.CorsairSessionState.CSS_Connected:
                self.connected.set()
            else:
                self.connected.clear()

        if self.sdk.connect(changed) != cue.CorsairError.CE_Success:
            raise ConnectionError("iCUE nicht erreichbar")
        # cuesdk 4.0.3 drops its reference before the native disconnect callback.
        self.callback = self.sdk.session_state_changed_event_handler

    def send(self, rgb):
        cue = self.cue
        if not self.connected.is_set():
            self.targets.clear()
            self.scan_at = 0.0
            return "Warte auf iCUE"
        now = time.monotonic()
        if now >= self.scan_at:
            self.scan_at = now + 4
            devices, err = self.sdk.get_devices(cue.CorsairDeviceFilter(cue.CorsairDeviceType.CDT_All))
            if err != cue.CorsairError.CE_Success:
                raise ConnectionError("iCUE getrennt")
            allowed = {"LIGHTING NODE CORE": "Lüfter", "VENGEANCE RGB PRO": "RAM"}
            for device in devices:
                name = allowed.get(device.model.upper())
                key = device.device_id
                if not name or key in self.targets:
                    continue
                positions, _ = self.sdk.get_led_positions(key)
                if not positions:
                    continue
                access = cue.CorsairAccessLevel.CAL_ExclusiveLightingControl
                if self.sdk.request_control(key, access) == cue.CorsairError.CE_Success:
                    self.targets[key] = (name, positions)
        for key, (_, positions) in list(self.targets.items()):
            colors = [cue.CorsairLedColor(p.id, *rgb, 255) for p in positions]
            if self.sdk.set_led_colors(key, colors) != cue.CorsairError.CE_Success:
                self.targets.pop(key)
                self.sdk.release_control(key)
        return " + ".join(sorted(name for name, _ in self.targets.values())) or "Keine Freigabe"

    def close(self):
        for key in self.targets:
            with suppress(Exception):
                self.sdk.release_control(key)
        self.sdk.disconnect()


class Logitech:
    def __init__(self):
        path = Path(os.environ["ProgramFiles"]) / "LGHUB" / "sdks" / "sdk_legacy_led_x64.dll"
        if not path.is_absolute() or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise OSError("G HUB benötigt 64 Bit")
        self.dll = ctypes.CDLL(str(path))
        for fn in ("InitWithName", "SetTargetDevice", "SetLighting",
                   "SaveCurrentLighting", "RestoreLighting"):
            getattr(self.dll, "LogiLed" + fn).restype = ctypes.c_bool
        self.dll.LogiLedShutdown.restype = None
        self.saved = False
        if not self.dll.LogiLedInitWithName(b"LightControl"):
            raise ConnectionError("G HUB nicht erreichbar")
        self.ready_at = time.monotonic() + 1

    def send(self, rgb):
        if time.monotonic() < self.ready_at:
            return "Verbinde …"
        led = self.dll
        if not self.saved:
            # Keep RGB (2) and per-key (4) selected together. Switching masks
            # between zone writes leaves the G713 out of the animation.
            self.saved = led.LogiLedSetTargetDevice(6) and led.LogiLedSaveCurrentLighting()
            if not self.saved:
                raise ConnectionError("G HUB nicht bereit")
        pct = tuple(round(v * 100 / 255) for v in rgb)
        if not led.LogiLedSetLighting(*pct):
            raise ConnectionError("G HUB getrennt")
        return "Aktiv"

    def close(self):
        try:
            if self.saved and self.dll.LogiLedSetTargetDevice(6):
                self.dll.LogiLedRestoreLighting()
        finally:
            self.dll.LogiLedShutdown()


def effect_color(cfg, phase: float, level: float) -> tuple[int, int, int]:
    """Render one common color. A full cycle starts and ends at the first color."""
    if cfg.sync_effect == "rainbow":
        return tuple(round(255 * v) for v in colorsys.hsv_to_rgb(phase, 1, level))

    color = bytes.fromhex(cfg.sync_color[1:])
    if cfg.sync_effect in ("pulse", "fade"):
        mix = (1 - math.cos(math.tau * phase)) / 2
        if cfg.sync_effect == "pulse":
            level *= 1 - 0.9 * mix
        else:
            target = bytes.fromhex(cfg.sync_color_b[1:])
            return tuple(round((a + (b - a) * mix) * level) for a, b in zip(color, target))
    return tuple(round(v * level) for v in color)


class DeviceSync:
    """One clock for all devices. The monitor engine only samples the latest color."""

    def __init__(self, config, audio):
        self.config = config
        self.audio = audio
        self.color = None
        self.status = {"corsair": "Aus", "logitech": "Aus"}
        self.active = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="DeviceSync", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run(self):
        adapters = {"corsair": Corsair, "logitech": Logitech}
        outputs = {}
        retry = {}
        phase = 0.0
        last_effect = None
        last = time.monotonic()
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                dt, last = min(now - last, 0.15), now
                if not self.active:
                    last_effect = None
                    self.color = None
                    for key in list(outputs):
                        with suppress(Exception):
                            outputs.pop(key).close()
                    retry.clear()
                    for key in adapters:
                        self.status[key] = "Aus"
                    self._stop.wait(0.15)
                    continue

                cfg = self.config
                level = max(1, min(100, cfg.sync_brightness)) / 100
                if cfg.sync_effect != last_effect:
                    phase = 0.0
                    last_effect = cfg.sync_effect
                else:
                    phase = (phase + dt / max(3, min(60, cfg.sync_period))) % 1
                if cfg.sync_music:
                    audio = self.audio.get_levels()
                    pulse = min(1, (audio.volume + audio.beat * 0.45) * cfg.sync_sensitivity)
                    level *= 0.15 + 0.85 * pulse
                self.color = effect_color(cfg, phase, level)
                for key, adapter in adapters.items():
                    if now < retry.get(key, 0):
                        continue
                    try:
                        if key not in outputs:
                            outputs[key] = adapter()
                        self.status[key] = outputs[key].send(self.color)
                    except Exception as exc:
                        self.status[key] = ("SDK fehlt" if isinstance(exc, (ImportError, FileNotFoundError))
                                            else "Nicht verbunden")
                        retry[key] = now + 5
                        if key in outputs:
                            with suppress(Exception):
                                outputs.pop(key).close()
                self._stop.wait(max(0.005, 0.05 - (time.monotonic() - now)))
        finally:
            for output in outputs.values():
                with suppress(Exception):
                    output.close()
