"""Background 30 FPS lighting engine for LightControl."""

from __future__ import annotations

import colorsys
import math
import threading
import time
from typing import Callable, List, Optional, Tuple

from audio_capture import AudioLevels, WasapiLoopbackAnalyzer
from config import AppConfig
from hid_controller import DeviceInfo, RobobloqController
from pc_sync import DeviceSync
from screen_capture import MonitorInfo, ScreenSampler, list_monitors


def kelvin_to_rgb(kelvin: int) -> Tuple[int, int, int]:
    """Convert color temperature (1600K..6500K) calibrated for real WS2812/RGB LED strips.

    Uncalibrated RGB LED strips have a ~10,000K icy-blue native white point because the blue
    and green dies are much brighter than red. This curve compensates so 4000K looks genuinely
    neutral white and 1800K-2700K looks truly warm with minimal blue light.
    """
    k = max(1600, min(6500, int(kelvin)))
    t = (k - 1600.0) / (6500.0 - 1600.0)  # 0.0 (1600K) .. 1.0 (6500K)
    r = 255.0
    # Calibrated so 4000K hits user's exact neutral white (255, 168, 84)
    g = 62.0 + 193.0 * (t ** 0.85)
    if k <= 1950:
        b = 0.0
    else:
        tb = (k - 1950.0) / (6500.0 - 1950.0)
        b = 205.0 * (tb ** 1.12)
    return (int(round(r)), int(round(g)), int(round(b)))


class LightingEngine:
    """Drives the LED controller in a background thread and exposes live preview state."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.controller = RobobloqController()
        self.audio = WasapiLoopbackAnalyzer()
        self.sync = DeviceSync(config, self.audio)
        self._before_sync = None
        self.monitors: List[MonitorInfo] = list_monitors()

        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._sampler: Optional[ScreenSampler] = None

        self._phase: float = 0.0
        self._prev_colors: List[Tuple[float, float, float]] = []
        self._preview_colors: List[Tuple[int, int, int]] = [(0, 0, 0)] * config.led_count
        self._last_brightness_sent: int = -1
        self._last_static_sent: Optional[Tuple[int, int, int, str, int]] = None
        self._was_off: bool = False
        self._session_locked: bool = False
        self._system_suspended: bool = False
        self._system_shutting_down: bool = False
        self._ambi_fps: float = 0.0

        self.on_status_change: Optional[Callable[[bool, Optional[DeviceInfo]], None]] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.sync.start()
        self._thread = threading.Thread(
            target=self._loop, name="LightingEngine", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.audio.stop()
        if self._sampler is not None:
            self._sampler.close()
            self._sampler = None
        should_turn_off = self.config.auto_off_on_exit or (
            self._system_shutting_down and self.config.auto_off_on_shutdown
        )
        if should_turn_off and self.controller.is_connected:
            try:
                self.controller.turn_off(self.config.led_count)
            except Exception:
                pass
        elif self._before_sync is not None and self.controller.is_connected and not self._was_off:
            try:
                self.controller.set_brightness(max(1, self.config.brightness))
                self.controller.set_leds(self._before_sync, self.config.color_order)
            except ConnectionError:
                pass
        self.controller.disconnect()
        self.sync.stop()

    def refresh_monitors(self) -> List[MonitorInfo]:
        self.monitors = list_monitors()
        return self.monitors

    def set_session_locked(self, locked: bool) -> None:
        with self._lock:
            self._session_locked = locked
            self._last_static_sent = None

    def handle_system_shutdown(self) -> None:
        """Synchronously turn LEDs off when Windows shuts down, restarts, or logs off."""
        with self._lock:
            self._system_shutting_down = True
            if not self.config.auto_off_on_shutdown:
                return
            self._was_off = True
            self._last_static_sent = None
            self._preview_colors = [(0, 0, 0)] * self.config.led_count
        if self.controller.is_connected:
            try:
                self.controller.turn_off(self.config.led_count)
            except Exception:
                pass

    def set_system_suspended(self, suspended: bool) -> None:
        """Turn LEDs off immediately before Sleep/Hibernate and restore on wake (or cancelled shutdown)."""
        with self._lock:
            self._system_suspended = suspended
            if not suspended:
                self._system_shutting_down = False
                self._last_static_sent = None
                self._last_brightness_sent = -1
                return
            if not self.config.auto_off_on_shutdown:
                return
            self._was_off = True
            self._last_static_sent = None
            self._preview_colors = [(0, 0, 0)] * self.config.led_count
        if self.controller.is_connected:
            try:
                self.controller.turn_off(self.config.led_count)
            except Exception:
                pass

    def invalidate_cache(self) -> None:
        with self._lock:
            self._last_static_sent = None

    def disable_url_keyboard(self) -> bool:
        with self._lock:
            if not self.controller.is_connected:
                if not self.controller.connect():
                    return False
            self.controller.disable_open_url()
            self.config.url_keyboard_disabled = True
            self.config.save()
            return True

    def get_preview_colors_cw(self) -> List[Tuple[int, int, int]]:
        """Return current LED colors in clockwise front-view order (Left->Top->Right)."""
        with self._lock:
            cols = list(self._preview_colors)
            if self.config.start_corner == "bottom_right":
                return list(reversed(cols))
            return cols

    def get_screen_preview_b64(self) -> Optional[str]:
        if self.config.mode != "ambilight" or self._sampler is None:
            return None
        return self._sampler.get_preview_rgb_b64()

    def get_audio_levels(self) -> AudioLevels:
        return self.audio.get_levels()

    def get_live_state(self) -> dict:
        info = self.controller.info
        lv = self.audio.get_levels()
        return {
            "connected": self.controller.is_connected,
            "device": (
                {
                    "model": info.model,
                    "display_inches": info.display_inches,
                    "led_count": info.led_count,
                    "firmware": info.firmware,
                    "uuid": info.uuid_hex,
                }
                if info
                else None
            ),
            "leds_cw": self.get_preview_colors_cw(),
            "sync": {**self.sync.status, "rgb": self.sync.color, "monitor": self._before_sync is not None},
            "screen_b64": self.get_screen_preview_b64(),
            "screen_w": 64,
            "screen_h": 36,
            "ambi_fps": round(self._ambi_fps, 1),
            "audio": {
                "bass": round(lv.bass, 3),
                "mid": round(lv.mid, 3),
                "treble": round(lv.treble, 3),
                "volume": round(lv.volume, 3),
                "beat": round(lv.beat, 3),
                "active": lv.active,
            },
        }

    def _ensure_connected(self) -> bool:
        if self.controller.is_connected:
            return True
        ok = self.controller.connect()
        if ok:
            if self.controller.info and self.controller.info.led_count > 0:
                hw_n = self.controller.info.led_count
                if self.config.led_count != hw_n:
                    self.config.led_count = hw_n
                    self._rebalance_sides(hw_n)
            self._last_brightness_sent = -1
            self._last_static_sent = None
            if self.on_status_change:
                self.on_status_change(True, self.controller.info)
        return ok

    def _rebalance_sides(self, total: int) -> None:
        top = int(round(total * 0.52))
        side = max(1, (total - top) // 2)
        top = max(1, total - 2 * side)
        self.config.left_leds = side
        self.config.top_leds = top
        self.config.right_leds = side

    def _smooth_colors(
        self, target: List[Tuple[int, int, int]], smoothing: float
    ) -> List[Tuple[int, int, int]]:
        n = len(target)
        if len(self._prev_colors) != n or smoothing <= 0.01:
            self._prev_colors = [(float(r), float(g), float(b)) for r, g, b in target]
            return target
        alpha = max(0.06, 1.0 - min(0.90, smoothing))
        out: List[Tuple[int, int, int]] = []
        new_prev: List[Tuple[float, float, float]] = []
        for (pr, pg, pb), (tr, tg, tb) in zip(self._prev_colors, target):
            nr = pr + (tr - pr) * alpha
            ng = pg + (tg - pg) * alpha
            nb = pb + (tb - pb) * alpha
            new_prev.append((nr, ng, nb))
            out.append((int(round(nr)), int(round(ng)), int(round(nb))))
        self._prev_colors = new_prev
        return out

    def _render_rainbow(self, dt: float) -> List[Tuple[int, int, int]]:
        cfg = self.config
        n = max(1, cfg.led_count)
        self._phase = (self._phase + dt * cfg.rainbow_speed * cfg.rainbow_direction) % 1.0

        cw: List[Tuple[int, int, int]] = []
        for i in range(n):
            hue = (i / n * cfg.rainbow_cycles - self._phase) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, cfg.rainbow_saturation, 1.0)
            cw.append((int(r * 255), int(g * 255), int(b * 255)))

        if cfg.start_corner == "bottom_right":
            cw.reverse()
        return cw

    def _render_ambilight(self) -> List[Tuple[int, int, int]]:
        cfg = self.config
        if self._sampler is None:
            self._sampler = ScreenSampler(64, 36)
        if not self.monitors:
            self.monitors = list_monitors()
        if not self.monitors:
            return [(0, 0, 0)] * cfg.led_count

        mon_idx = max(0, min(len(self.monitors) - 1, cfg.monitor_index))
        mon = self.monitors[mon_idx]

        raw_cols = self._sampler.capture_3side(
            monitor=mon,
            left_count=max(0, cfg.left_leds),
            top_count=max(0, cfg.top_leds),
            right_count=max(0, cfg.right_leds),
            start_corner=cfg.start_corner,
            depth_pct=cfg.ambi_depth_pct,
            saturation=cfg.ambi_saturation,
            black_threshold=cfg.ambi_black_threshold,
            warmth=cfg.ambi_warmth,
            boost=cfg.ambi_boost,
            vibrance=cfg.ambi_vibrance,
            ambient_floor=cfg.ambi_floor,
            area_blur=cfg.ambi_area_blur,
        )
        if len(raw_cols) < cfg.led_count:
            raw_cols.extend([(0, 0, 0)] * (cfg.led_count - len(raw_cols)))
        elif len(raw_cols) > cfg.led_count:
            raw_cols = raw_cols[: cfg.led_count]

        return self._smooth_colors(raw_cols, cfg.ambi_smoothing)

    def _render_music(self, dt: float) -> List[Tuple[int, int, int]]:
        cfg = self.config
        n = max(1, cfg.led_count)
        lv = self.audio.get_levels()
        sens = cfg.music_sensitivity
        bass = min(1.0, lv.bass * sens)
        mid = min(1.0, lv.mid * sens)
        treb = min(1.0, lv.treble * sens)
        vol = min(1.0, lv.volume * sens)
        beat = min(1.0, lv.beat * sens)

        cw: List[Tuple[int, int, int]] = []
        style = cfg.music_style

        if style == "rainbow_beat":
            speed = cfg.rainbow_speed + 0.15 + beat * 0.9 + bass * 0.4
            self._phase = (self._phase + dt * speed * cfg.rainbow_direction) % 1.0
            val = min(1.0, 0.12 + vol * 0.78 + beat * 0.35)
            for i in range(n):
                hue = (i / n * cfg.rainbow_cycles - self._phase) % 1.0
                r, g, b = colorsys.hsv_to_rgb(hue, cfg.rainbow_saturation, val)
                cw.append((int(r * 255), int(g * 255), int(b * 255)))

        elif style == "vu_meter":
            half = n / 2.0
            lit = vol * half
            for i in range(n):
                dist = i if i < half else (n - 1 - i)
                pos = dist / max(1.0, half)
                if dist <= lit:
                    hue = max(0.0, 0.33 - pos * 0.36)
                    r, g, b = colorsys.hsv_to_rgb(hue, 0.95, 1.0)
                    cw.append((int(r * 255), int(g * 255), int(b * 255)))
                else:
                    cw.append((4, 2, 8))

        elif style == "warm_beat":
            self._phase = (self._phase + dt * (0.2 + bass * 0.8)) % 1.0
            for i in range(n):
                wave = 0.5 + 0.5 * math.sin((i / n) * math.tau * 2.0 - self._phase * math.tau)
                intensity = min(1.0, 0.10 + bass * 0.70 + mid * 0.25 * wave + beat * 0.30)
                cw.append(
                    (
                        int(255 * intensity),
                        int((110 + 55 * mid) * intensity),
                        int((14 + 18 * treb) * intensity),
                    )
                )

        else:
            self._phase = (self._phase + dt * 0.12) % 1.0
            half = max(1.0, (n - 1) / 2.0)
            for i in range(n):
                pos = 1.0 - abs(i - half) / half
                if pos < 0.38:
                    w_b = 1.0 - pos / 0.38
                    hue = (0.96 + self._phase * 0.08) % 1.0
                    val = min(1.0, 0.06 + bass * (0.75 + 0.35 * w_b) + beat * 0.25)
                elif pos < 0.72:
                    hue = (0.55 + (pos - 0.38) * 0.6 + self._phase * 0.2) % 1.0
                    val = min(1.0, 0.06 + mid * 0.95 + bass * 0.20)
                else:
                    hue = (0.14 + self._phase * 0.3) % 1.0
                    val = min(1.0, 0.05 + treb * 1.05 + mid * 0.25)
                r, g, b = colorsys.hsv_to_rgb(hue, 0.95, val)
                cw.append((int(r * 255), int(g * 255), int(b * 255)))

        if cfg.start_corner == "bottom_right":
            cw.reverse()
        return self._smooth_colors(cw, cfg.music_smoothing)

    def _render_calibrate(self, now: float) -> List[Tuple[int, int, int]]:
        cfg = self.config
        cw = (
            [(255, 25, 25)] * max(0, cfg.left_leds)
            + [(25, 255, 45)] * max(0, cfg.top_leds)
            + [(30, 90, 255)] * max(0, cfg.right_leds)
        )
        if len(cw) < cfg.led_count:
            cw.extend([(120, 0, 120)] * (cfg.led_count - len(cw)))
        elif len(cw) > cfg.led_count:
            cw = cw[: cfg.led_count]

        if cfg.start_corner == "bottom_right":
            cw.reverse()

        blink = int(now * 2.5) % 2 == 0
        if cw:
            cw[0] = (255, 255, 255) if blink else (40, 40, 40)
        return cw

    def _loop(self) -> None:
        last_t = time.perf_counter()
        reconnect_cooldown = 0.0

        while self._running:
            now = time.perf_counter()
            dt = min(0.1, max(0.001, now - last_t))
            last_t = now

            cfg = self.config
            effective_on = (
                cfg.power_on
                and not (self._system_shutting_down and cfg.auto_off_on_shutdown)
                and not (self._system_suspended and cfg.auto_off_on_shutdown)
                and not (self._session_locked and cfg.auto_off_on_lock)
            )

            self.sync.active = cfg.sync_enabled and not (
                self._system_suspended or self._system_shutting_down or self._session_locked
            )
            override = self.sync.active and cfg.sync_monitor and effective_on
            if (effective_on and not override and cfg.mode == "music") or (self.sync.active and cfg.sync_music):
                self.audio.start()
            else:
                if self.audio._running:
                    self.audio.stop()

            if not self.controller.is_connected:
                if now >= reconnect_cooldown:
                    reconnect_cooldown = now + 2.0
                    if not self._ensure_connected():
                        if self.on_status_change:
                            self.on_status_change(False, None)
                        time.sleep(0.25)
                        continue
                else:
                    time.sleep(0.15)
                    continue

            try:
                if not override and self._before_sync is not None:
                    self._before_sync = None
                    self._last_static_sent = None
                    self._last_brightness_sent = -1

                if not effective_on:
                    if not self._was_off:
                        self.controller.turn_off(cfg.led_count)
                        self._was_off = True
                        self._last_static_sent = None
                        with self._lock:
                            self._preview_colors = [(0, 0, 0)] * cfg.led_count
                    time.sleep(0.1)
                    continue

                self._was_off = False

                rgb = self.sync.color if override else None
                # The shared color already contains the PC brightness.
                brightness = 100 if rgb is not None else max(1, cfg.brightness)
                if brightness != self._last_brightness_sent:
                    self.controller.set_brightness(brightness)
                    self._last_brightness_sent = brightness
                    time.sleep(0.005)

                mode = cfg.mode
                if rgb is not None:
                    if self._before_sync is None:
                        self._before_sync = self._preview_colors
                    cols = [rgb] * cfg.led_count
                    self.controller.set_leds(cols, cfg.color_order)
                    with self._lock:
                        self._preview_colors = cols
                    time.sleep(0.03)
                elif mode == "warm_white":
                    key = (
                        cfg.static_r,
                        cfg.static_g,
                        cfg.static_b,
                        cfg.color_order,
                        cfg.led_count,
                    )
                    if self._last_static_sent != key:
                        cols = [(cfg.static_r, cfg.static_g, cfg.static_b)] * cfg.led_count
                        self.controller.set_leds(cols, cfg.color_order)
                        self._last_static_sent = key
                        with self._lock:
                            self._preview_colors = cols
                    time.sleep(0.05)

                elif mode == "rainbow":
                    self._last_static_sent = None
                    cols = self._render_rainbow(dt)
                    self.controller.set_leds(cols, cfg.color_order)
                    with self._lock:
                        self._preview_colors = cols
                    elapsed = time.perf_counter() - now
                    time.sleep(max(0.005, (1.0 / 33.0) - elapsed))

                elif mode == "ambilight":
                    self._last_static_sent = None
                    t_a0 = time.perf_counter()
                    cols = self._render_ambilight()
                    self.controller.set_leds(cols, cfg.color_order)
                    with self._lock:
                        self._preview_colors = cols
                    frame_dt = max(0.001, time.perf_counter() - t_a0)
                    self._ambi_fps = self._ambi_fps * 0.8 + min(60.0, 1.0 / frame_dt) * 0.2
                    time.sleep(max(0.004, (1.0 / 30.0) - frame_dt))

                elif mode == "music":
                    self._last_static_sent = None
                    cols = self._render_music(dt)
                    self.controller.set_leds(cols, cfg.color_order)
                    with self._lock:
                        self._preview_colors = cols
                    elapsed = time.perf_counter() - now
                    time.sleep(max(0.005, (1.0 / 35.0) - elapsed))

                elif mode == "calibrate":
                    self._last_static_sent = None
                    cols = self._render_calibrate(now)
                    self.controller.set_leds(cols, cfg.color_order)
                    with self._lock:
                        self._preview_colors = cols
                    time.sleep(0.1)

                else:
                    time.sleep(0.1)

            except ConnectionError:
                self.controller.disconnect()
                if self.on_status_change:
                    self.on_status_change(False, None)
                reconnect_cooldown = time.perf_counter() + 1.5
                time.sleep(0.2)
            except Exception:
                time.sleep(0.1)
