"""Local JSON configuration & profile persistence for LightControl."""

from __future__ import annotations

import copy
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List

APP_DIR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
CONFIG_PATH = APP_DIR / "settings.json"


def valid_sync_setting(key: str, value: Any) -> bool:
    if key == "sync_effect":
        return value in ("rainbow", "solid", "pulse", "fade")
    if key in ("sync_color", "sync_color_b"):
        return isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) is not None
    return True


# Keys that belong to a switchable lighting profile (everything else is global hardware setup)
PROFILE_KEYS = (
    "mode",
    "brightness",
    "static_r",
    "static_g",
    "static_b",
    "kelvin",
    "rainbow_speed",
    "rainbow_direction",
    "rainbow_cycles",
    "rainbow_saturation",
    "monitor_index",
    "ambi_smoothing",
    "ambi_saturation",
    "ambi_depth_pct",
    "ambi_black_threshold",
    "ambi_warmth",
    "ambi_boost",
    "ambi_vibrance",
    "ambi_floor",
    "ambi_area_blur",
    "music_style",
    "music_sensitivity",
    "music_smoothing",
)


def default_profiles() -> Dict[str, Dict[str, Any]]:
    return {
        "Abend-Warmweiß": {
            "mode": "warm_white",
            "brightness": 72,
            "kelvin": 2100,
            "static_r": 255,
            "static_g": 92,
            "static_b": 4,
        },
        "Gemütlich 2500K": {
            "mode": "warm_white",
            "brightness": 85,
            "kelvin": 2700,
            "static_r": 255,
            "static_g": 128,
            "static_b": 22,
        },
        "Ambilight Gaming": {
            "mode": "ambilight",
            "brightness": 95,
            "monitor_index": 0,
            "ambi_smoothing": 0.40,
            "ambi_saturation": 1.28,
            "ambi_depth_pct": 22,
            "ambi_black_threshold": 18,
            "ambi_warmth": 0.0,
            "ambi_boost": 1.20,
            "ambi_vibrance": 0.20,
            "ambi_floor": 0,
            "ambi_area_blur": 3,
        },
        "Regenbogen Kreis": {
            "mode": "rainbow",
            "brightness": 80,
            "rainbow_speed": 0.18,
            "rainbow_direction": 1,
            "rainbow_cycles": 1.0,
            "rainbow_saturation": 1.0,
        },
        "Musik-Sync": {
            "mode": "music",
            "brightness": 90,
            "music_style": "spectrum",
            "music_sensitivity": 1.5,
            "music_smoothing": 0.30,
        },
    }


@dataclass
class AppConfig:
    # Runtime state only. Keep these out of the dataclass fields and settings.json.
    _path = CONFIG_PATH
    save_failed = False
    sync_monitor = False  # Explicit session-only override, never part of a profile.

    # General / Global setup
    power_on: bool = True
    mode: str = "warm_white"  # warm_white | rainbow | ambilight | music | calibrate
    brightness: int = 80  # 1..100 %
    color_order: str = "RGB"  # RGB, GRB, BRG, RBG, GBR, BGR
    auto_off_on_shutdown: bool = True
    auto_off_on_exit: bool = False
    auto_off_on_lock: bool = True
    url_keyboard_disabled: bool = False

    sync_enabled: bool = False
    sync_effect: str = "rainbow"
    sync_color: str = "#008cff"
    sync_color_b: str = "#ff4081"
    sync_music: bool = False
    sync_brightness: int = 80
    sync_period: int = 15
    sync_sensitivity: float = 1.5

    # 3-side monitor layout (total defaults to 66 LEDs: 16 left + 34 top + 16 right)
    led_count: int = 66
    left_leds: int = 16
    top_leds: int = 34
    right_leds: int = 16
    start_corner: str = "bottom_left"  # bottom_left (CW: L->T->R) | bottom_right (CCW: R->T->L)

    # Static / Warm White (low blue light defaults)
    static_r: int = 255
    static_g: int = 118
    static_b: int = 18
    kelvin: int = 1950

    # Rainbow (circular loop around monitor)
    rainbow_speed: float = 0.18  # cycles per second (0.02 .. 2.0)
    rainbow_direction: int = 1  # 1 = clockwise, -1 = counter-clockwise
    rainbow_cycles: float = 1.0  # rainbow repetitions along strip (0.25 .. 3.0)
    rainbow_saturation: float = 1.0  # 0.2 .. 1.0

    # Ambilight (Screen-Sync)
    monitor_index: int = 0
    ambi_smoothing: float = 0.40  # 0.0 (instant) .. 0.88 (very smooth)
    ambi_saturation: float = 1.28  # 0.5 .. 2.2
    ambi_depth_pct: int = 22  # 6 .. 40 % of screen edge sampled
    ambi_black_threshold: int = 18  # 0 .. 50 (soft-knee dark suppression)
    ambi_warmth: float = 0.0  # 0.0 .. 0.55 blue-light reduction on ambilight
    ambi_boost: float = 1.20  # 0.6 .. 2.5 brightness gain
    ambi_vibrance: float = 0.20  # 0.0 .. 1.0 gentle dominant-color emphasis
    ambi_floor: int = 0  # 0 .. 28 subtle warm minimum ambient glow
    ambi_area_blur: int = 3  # 0 .. 6 broad area overlap & spatial smoothing radius

    # Music Sync (WASAPI Loopback)
    music_style: str = "spectrum"  # spectrum | rainbow_beat | vu_meter | warm_beat
    music_sensitivity: float = 1.5  # 0.3 .. 4.0
    music_smoothing: float = 0.30  # 0.0 .. 0.80

    # Profiles
    active_profile: str = "Abend-Warmweiß"
    auto_save_profile: bool = False
    profiles: Dict[str, Dict[str, Any]] = field(default_factory=default_profiles)

    def snapshot_profile_data(self) -> Dict[str, Any]:
        return {k: copy.deepcopy(getattr(self, k)) for k in PROFILE_KEYS}

    def sync_active_profile_if_enabled(self) -> None:
        if self.auto_save_profile and self.active_profile and self.active_profile in self.profiles:
            self.profiles[self.active_profile] = self.snapshot_profile_data()

    # Profile operations return None for rejected input, otherwise the write result.
    def apply_profile(self, name: str) -> bool | None:
        if name not in self.profiles:
            return None
        pdata = self.profiles[name]
        for k, v in pdata.items():
            if k in PROFILE_KEYS and hasattr(self, k):
                setattr(self, k, copy.deepcopy(v))
        self.active_profile = name
        self.sync_monitor = False
        self.power_on = True
        return self.save()

    @staticmethod
    def _sanitize_profile_name(name: str) -> str:
        clean = "".join(ch for ch in name if ch.isprintable()).strip()
        if not clean or len(clean) > 64:
            return ""
        return clean

    def save_as_profile(self, name: str) -> bool | None:
        clean = self._sanitize_profile_name(name)
        if not clean:
            return None
        self.profiles[clean] = self.snapshot_profile_data()
        self.active_profile = clean
        return self.save()

    def delete_profile(self, name: str) -> bool | None:
        if name not in self.profiles or len(self.profiles) <= 1:
            return None
        del self.profiles[name]
        if self.active_profile == name:
            self.active_profile = next(iter(self.profiles.keys()))
        return self.save()

    def rename_profile(self, old_name: str, new_name: str) -> bool | None:
        clean = self._sanitize_profile_name(new_name)
        if not clean or old_name not in self.profiles or clean in self.profiles:
            return None
        new_dict: Dict[str, Dict[str, Any]] = {}
        for k, v in self.profiles.items():
            new_dict[clean if k == old_name else k] = v
        self.profiles = new_dict
        if self.active_profile == old_name:
            self.active_profile = clean
        return self.save()

    def is_profile_dirty(self) -> bool:
        if not self.active_profile or self.active_profile not in self.profiles:
            return False
        saved = self.profiles[self.active_profile]
        for k, v in saved.items():
            if k in PROFILE_KEYS and getattr(self, k, None) != v:
                return True
        return False

    def profile_names(self) -> List[str]:
        return list(self.profiles.keys())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["profile_dirty"] = self.is_profile_dirty()
        d["save_failed"] = self.save_failed
        d["sync_monitor"] = self.sync_monitor
        return d

    def save(self, path: Path | None = None) -> bool:
        path = self._path if path is None else path
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            self.save_failed = True
            return False
        self.save_failed = False
        return True

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        if not path.exists():
            cfg = cls()
            cfg._path = path
            cfg.save()
            return cfg
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            valid = set(cls.__dataclass_fields__.keys())
            filtered = {k: v for k, v in data.items() if k in valid and valid_sync_setting(k, v)}
            cfg = cls(**filtered)
            if not cfg.profiles:
                cfg.profiles = default_profiles()
        except Exception:
            cfg = cls()
        cfg._path = path
        return cfg
