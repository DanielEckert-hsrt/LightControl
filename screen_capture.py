"""Fast pure-Win32 GDI HALFTONE screen capture and smooth area-based 3-sided Ambilight sampler.

Designed for natural, cinema-grade Ambilight on WS2812/Robobloq RGB strips:
- Broad overlapping area zones along Left, Top, and Right monitor edges (never pinpoint)
- 1D spatial Gaussian smoothing along the LED strip for soft wall gradients
- Soft-knee black-level roll-off + luminance-gated saturation so black stays truly black (never blue!)
- Natural LED white-balance correction (tames the overly strong blue die on RGB LED strips)
"""

from __future__ import annotations

import base64
import colorsys
import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass
from typing import List, Optional, Tuple

_user32 = ctypes.windll.user32
_gdi32 = ctypes.windll.gdi32

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass

SRCCOPY = 0x00CC0020
HALFTONE = 4
BI_RGB = 0
DIB_RGB_COLORS = 0

# Real-world white-balance compensation calibrated to user's strip (neutral white = 255, 168, 84)
LED_WB_R = 1.00
LED_WB_G = 0.68
LED_WB_B = 0.35


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wt.DWORD),
        ("szDevice", wt.WCHAR * 32),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


_gdi32.CreateDCW.restype = ctypes.c_void_p
_gdi32.CreateDCW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p]
_gdi32.CreateDIBSection.restype = ctypes.c_void_p
_gdi32.CreateDIBSection.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(_BITMAPINFOHEADER),
    wt.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_void_p,
    wt.DWORD,
]
_gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
_gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
_gdi32.SelectObject.restype = ctypes.c_void_p
_gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
_gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
_gdi32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
_gdi32.SetBrushOrgEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
_gdi32.StretchBlt.argtypes = [
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.DWORD,
]


@dataclass
class MonitorInfo:
    index: int
    device: str
    left: int
    top: int
    width: int
    height: int
    is_primary: bool

    @property
    def label(self) -> str:
        tag = " (Hauptmonitor)" if self.is_primary else ""
        return f"Monitor {self.index + 1}: {self.width}×{self.height}{tag}"

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "device": self.device,
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
            "is_primary": self.is_primary,
            "label": self.label,
        }


def list_monitors() -> List[MonitorInfo]:
    monitors: List[MonitorInfo] = []

    @ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(_RECT),
        ctypes.c_long,
    )
    def _cb(hmon, _hdc, _lprc, _data):
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if _user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            monitors.append(
                MonitorInfo(
                    index=len(monitors),
                    device=mi.szDevice,
                    left=mi.rcMonitor.left,
                    top=mi.rcMonitor.top,
                    width=mi.rcMonitor.right - mi.rcMonitor.left,
                    height=mi.rcMonitor.bottom - mi.rcMonitor.top,
                    is_primary=bool(mi.dwFlags & 1),
                )
            )
        return 1

    _user32.EnumDisplayMonitors(0, 0, _cb, 0)
    monitors.sort(key=lambda m: (not m.is_primary, m.left, m.top))
    for i, m in enumerate(monitors):
        m.index = i
    return monitors


def _spatial_blur(
    colors: List[Tuple[float, float, float]], radius: int
) -> List[Tuple[float, float, float]]:
    """Smooth neighboring LEDs along the strip with a triangular/Gaussian-like kernel."""
    if radius <= 0 or len(colors) < 3:
        return colors
    n = len(colors)
    out: List[Tuple[float, float, float]] = []
    for i in range(n):
        sr = sg = sb = wsum = 0.0
        lo = max(0, i - radius)
        hi = min(n - 1, i + radius)
        for j in range(lo, hi + 1):
            w = float(radius + 1 - abs(j - i))
            cr, cg, cb = colors[j]
            sr += cr * w
            sg += cg * w
            sb += cb * w
            wsum += w
        out.append((sr / wsum, sg / wsum, sb / wsum))
    return out


class ScreenSampler:
    """Captures a monitor into a 64x36 BGRA grid using HALFTONE area averaging."""

    def __init__(self, grid_w: int = 64, grid_h: int = 36) -> None:
        self.grid_w = grid_w
        self.grid_h = grid_h
        self._hdc_screen = _gdi32.CreateDCW("DISPLAY", None, None, None)
        self._hdc_mem = _gdi32.CreateCompatibleDC(self._hdc_screen)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(bmi)
        bmi.biWidth = grid_w
        bmi.biHeight = -grid_h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB
        self._bits_ptr = ctypes.c_void_p()
        self._hbmp = _gdi32.CreateDIBSection(
            self._hdc_mem,
            ctypes.byref(bmi),
            DIB_RGB_COLORS,
            ctypes.byref(self._bits_ptr),
            None,
            0,
        )
        self._old_bmp = _gdi32.SelectObject(self._hdc_mem, self._hbmp)
        _gdi32.SetStretchBltMode(self._hdc_mem, HALFTONE)
        _gdi32.SetBrushOrgEx(self._hdc_mem, 0, 0, None)
        self._buf_type = ctypes.c_ubyte * (grid_w * grid_h * 4)
        self._last_raw_bgra: Optional[bytes] = None

    def close(self) -> None:
        if self._hdc_mem:
            if self._old_bmp:
                _gdi32.SelectObject(self._hdc_mem, self._old_bmp)
                self._old_bmp = None
            if self._hbmp:
                _gdi32.DeleteObject(self._hbmp)
                self._hbmp = None
            _gdi32.DeleteDC(self._hdc_mem)
            self._hdc_mem = None
        if self._hdc_screen:
            _gdi32.DeleteDC(self._hdc_screen)
            self._hdc_screen = None

    def get_preview_rgb_b64(self) -> Optional[str]:
        raw = self._last_raw_bgra
        if not raw:
            return None
        rgb = bytearray(self.grid_w * self.grid_h * 3)
        rgb[0::3] = raw[2::4]
        rgb[1::3] = raw[1::4]
        rgb[2::3] = raw[0::4]
        return base64.b64encode(bytes(rgb)).decode("ascii")

    def capture_3side(
        self,
        monitor: MonitorInfo,
        left_count: int,
        top_count: int,
        right_count: int,
        start_corner: str = "bottom_left",
        depth_pct: int = 22,
        saturation: float = 1.25,
        black_threshold: int = 18,
        warmth: float = 0.0,
        boost: float = 1.15,
        vibrance: float = 0.20,
        ambient_floor: int = 0,
        area_blur: int = 3,
    ) -> List[Tuple[int, int, int]]:
        """Sample broad overlapping monitor edge zones and return natural smooth RGB colors."""
        ok = _gdi32.StretchBlt(
            self._hdc_mem,
            0,
            0,
            self.grid_w,
            self.grid_h,
            self._hdc_screen,
            monitor.left,
            monitor.top,
            monitor.width,
            monitor.height,
            SRCCOPY,
        )
        if not ok:
            return [(0, 0, 0)] * (left_count + top_count + right_count)

        raw = bytes(self._buf_type.from_address(self._bits_ptr.value))
        self._last_raw_bgra = raw
        w, h = self.grid_w, self.grid_h
        stride = w * 4

        depth_x = max(3, int(round(w * depth_pct / 100.0)))
        depth_y = max(3, int(round(h * depth_pct / 100.0)))
        # Skip 1px outermost bezel/border artifact when sampling
        inset_x = 1 if depth_x > 4 else 0
        inset_y = 1 if depth_y > 4 else 0

        # Broad overlapping window along each edge so every LED reads a true area, not a 1px sliver
        overlap = 1.5 + max(0, min(6, int(area_blur))) * 0.55
        vib = max(0.0, min(1.0, float(vibrance)))

        def sample_raw_area(x0: int, y0: int, x1: int, y1: int) -> Tuple[float, float, float]:
            x0 = max(0, min(w - 1, x0))
            x1 = max(x0 + 1, min(w, x1))
            y0 = max(0, min(h - 1, y0))
            y1 = max(y0 + 1, min(h, y1))

            wr = wg = wb = wsum = 0.0
            for yy in range(y0, y1):
                row_off = yy * stride
                for xx in range(x0, x1):
                    p = row_off + xx * 4
                    pb = raw[p]
                    pg = raw[p + 1]
                    pr = raw[p + 2]
                    if vib > 0.01:
                        mx = pr if pr >= pg and pr >= pb else (pg if pg >= pb else pb)
                        mn = pr if pr <= pg and pr <= pb else (pg if pg <= pb else pb)
                        chroma = mx - mn
                        # Only add gentle vibrance weight to genuinely colorful/bright pixels
                        weight = 1.0 + vib * ((mx * 0.008) + (chroma * 0.025))
                    else:
                        weight = 1.0
                    wr += pr * weight
                    wg += pg * weight
                    wb += pb * weight
                    wsum += weight

            if wsum <= 0.0:
                return (0.0, 0.0, 0.0)
            return (wr / wsum, wg / wsum, wb / wsum)

        # Sample overlapping areas in clockwise front-view order: Left (bot->top), Top (L->R), Right (top->bot)
        cw_raw: List[Tuple[float, float, float]] = []

        if left_count > 0:
            step = h / left_count
            half_win = max(2.5, step * overlap)
            for i in range(left_count):
                cy = h - (i + 0.5) * step
                cw_raw.append(
                    sample_raw_area(
                        inset_x,
                        int(round(cy - half_win)),
                        depth_x,
                        int(round(cy + half_win)),
                    )
                )

        if top_count > 0:
            step = w / top_count
            half_win = max(3.0, step * overlap)
            for i in range(top_count):
                cx = (i + 0.5) * step
                cw_raw.append(
                    sample_raw_area(
                        int(round(cx - half_win)),
                        inset_y,
                        int(round(cx + half_win)),
                        depth_y,
                    )
                )

        if right_count > 0:
            step = h / right_count
            half_win = max(2.5, step * overlap)
            for i in range(right_count):
                cy = (i + 0.5) * step
                cw_raw.append(
                    sample_raw_area(
                        w - depth_x,
                        int(round(cy - half_win)),
                        w - inset_x,
                        int(round(cy + half_win)),
                    )
                )

        # Apply spatial smoothing along the strip so transitions between zones are silky & organic
        blur_r = max(0, min(6, int(area_blur)))
        if blur_r > 0:
            cw_raw = _spatial_blur(cw_raw, blur_r)

        # Post-process each LED with clean black-level roll-off, luminance-gated saturation & LED white balance
        bst = max(0.5, min(2.5, float(boost)))
        bt = max(0.0, float(black_threshold))
        flr = max(0, min(30, int(ambient_floor)))
        flr_rgb = (flr, int(flr * 0.55), int(flr * 0.14))  # Warm low-blue floor if enabled

        cw_out: List[Tuple[int, int, int]] = []
        for r, g, b in cw_raw:
            peak = max(r, g, b)

            # Soft-knee black suppression: dark greys/blacks fade cleanly to 0 instead of turning blue
            if peak <= bt:
                cw_out.append(flr_rgb if flr else (0, 0, 0))
                continue

            # Subtract black floor proportionally so dark shadows transition smoothly from 0
            if bt > 0.0:
                scale = (peak - bt) / max(1.0, 255.0 - bt)
                norm = (scale * 255.0) / peak
                r *= norm
                g *= norm
                b *= norm
                peak = max(r, g, b)

            # Luminance-gated saturation boost: NEVER amplify tiny blue tints in dark greys!
            if abs(saturation - 1.0) > 0.01 and peak > 10.0:
                # Ramp saturation boost smoothly from 0% at peak=15 to 100% at peak=85
                sat_gate = max(0.0, min(1.0, (peak - 15.0) / 70.0))
                eff_sat = 1.0 + (saturation - 1.0) * sat_gate
                hh, ss, vv = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
                ss = min(1.0, ss * eff_sat)
                rr, gg, bb = colorsys.hsv_to_rgb(hh, ss, vv)
                r, g, b = rr * 255.0, gg * 255.0, bb * 255.0

            # Gentle perceptual LED gamma (1.45 keeps blacks dark & colors punchy without crushing midtones)
            r = ((r / 255.0) ** 1.45) * 255.0 * bst
            g = ((g / 255.0) ** 1.45) * 255.0 * bst
            b = ((b / 255.0) ** 1.45) * 255.0 * bst

            # Natural RGB LED white-balance (prevents neutral dark/grey/white from looking blue!)
            r *= LED_WB_R
            g *= LED_WB_G
            b *= LED_WB_B

            # Optional extra evening warmth / blue-light reduction
            if warmth > 0.01:
                b *= max(0.15, 1.0 - warmth * 1.2)
                g *= max(0.65, 1.0 - warmth * 0.25)

            ro = max(flr_rgb[0], min(255, int(round(r))))
            go = max(flr_rgb[1], min(255, int(round(g))))
            bo = max(flr_rgb[2], min(255, int(round(b))))
            cw_out.append((ro, go, bo))

        if start_corner == "bottom_right":
            return list(reversed(cw_out))
        return cw_out
