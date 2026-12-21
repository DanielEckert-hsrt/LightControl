"""Pure-Python Windows WASAPI Loopback audio analyzer (zero external dependencies).

Captures live PC playback audio from the default Windows audio output (speakers / headset)
and computes real-time Bass, Mid, Treble, Volume, and Beat energy levels.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import struct
import threading
import time
from dataclasses import dataclass


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        s = s.strip("{}")
        parts = s.split("-")
        d4 = bytes.fromhex(parts[3] + parts[4])
        return cls(
            int(parts[0], 16),
            int(parts[1], 16),
            int(parts[2], 16),
            (ctypes.c_ubyte * 8)(*d4),
        )


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wt.WORD),
        ("nChannels", wt.WORD),
        ("nSamplesPerSec", wt.DWORD),
        ("nAvgBytesPerSec", wt.DWORD),
        ("nBlockAlign", wt.WORD),
        ("wBitsPerSample", wt.WORD),
        ("cbSize", wt.WORD),
    ]


CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IAudioClient = _GUID.from_str("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
IID_IAudioCaptureClient = _GUID.from_str("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")

CLSCTX_ALL = 23
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2

_ole32 = ctypes.windll.ole32


def _com_call(ptr: ctypes.c_void_p, vtbl_idx: int, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[vtbl_idx])
    return fn(ptr, *args)


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _com_call(ptr, 2, wt.ULONG, [])
        except Exception:
            pass
        ptr.value = None


@dataclass
class AudioLevels:
    bass: float = 0.0
    mid: float = 0.0
    treble: float = 0.0
    volume: float = 0.0
    beat: float = 0.0
    active: bool = False


class WasapiLoopbackAnalyzer:
    """Runs a lightweight background thread capturing WASAPI loopback audio."""

    def __init__(self) -> None:
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._levels = AudioLevels()
        self._agc_peak = 0.15

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._run_loop, name="WASAPI-Loopback", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        with self._lock:
            self._levels = AudioLevels()

    def get_levels(self) -> AudioLevels:
        with self._lock:
            lv = self._levels
            return AudioLevels(
                bass=lv.bass,
                mid=lv.mid,
                treble=lv.treble,
                volume=lv.volume,
                beat=lv.beat,
                active=lv.active,
            )

    def _run_loop(self) -> None:
        _ole32.CoInitializeEx(None, 0)
        try:
            while self._running:
                try:
                    self._capture_session()
                except Exception:
                    with self._lock:
                        self._levels.active = False
                    time.sleep(0.5)
        finally:
            _ole32.CoUninitialize()

    def _capture_session(self) -> None:
        enum_ptr = ctypes.c_void_p()
        dev_ptr = ctypes.c_void_p()
        ac_ptr = ctypes.c_void_p()
        cap_ptr = ctypes.c_void_p()
        pwfx = ctypes.POINTER(_WAVEFORMATEX)()

        try:
            hr = _ole32.CoCreateInstance(
                ctypes.byref(CLSID_MMDeviceEnumerator),
                None,
                CLSCTX_ALL,
                ctypes.byref(IID_IMMDeviceEnumerator),
                ctypes.byref(enum_ptr),
            )
            if hr != 0:
                raise OSError(f"CoCreateInstance failed: {hr:#x}")

            hr = _com_call(
                enum_ptr,
                4,
                ctypes.c_long,
                [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                0,
                0,
                ctypes.byref(dev_ptr),
            )
            if hr != 0:
                raise OSError(f"GetDefaultAudioEndpoint failed: {hr:#x}")

            hr = _com_call(
                dev_ptr,
                3,
                ctypes.c_long,
                [
                    ctypes.POINTER(_GUID),
                    wt.DWORD,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ],
                ctypes.byref(IID_IAudioClient),
                CLSCTX_ALL,
                None,
                ctypes.byref(ac_ptr),
            )
            if hr != 0:
                raise OSError(f"Activate IAudioClient failed: {hr:#x}")

            hr = _com_call(
                ac_ptr,
                8,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.POINTER(_WAVEFORMATEX))],
                ctypes.byref(pwfx),
            )
            if hr != 0:
                raise OSError(f"GetMixFormat failed: {hr:#x}")

            rate = pwfx.contents.nSamplesPerSec
            channels = pwfx.contents.nChannels
            bits = pwfx.contents.wBitsPerSample
            block_align = pwfx.contents.nBlockAlign

            hr = _com_call(
                ac_ptr,
                3,
                ctypes.c_long,
                [
                    ctypes.c_int,
                    wt.DWORD,
                    ctypes.c_longlong,
                    ctypes.c_longlong,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                ],
                AUDCLNT_SHAREMODE_SHARED,
                AUDCLNT_STREAMFLAGS_LOOPBACK,
                1_000_000,
                0,
                pwfx,
                None,
            )
            if hr != 0:
                raise OSError(f"Initialize loopback failed: {hr:#x}")

            hr = _com_call(
                ac_ptr,
                14,
                ctypes.c_long,
                [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(IID_IAudioCaptureClient),
                ctypes.byref(cap_ptr),
            )
            if hr != 0:
                raise OSError(f"GetService IAudioCaptureClient failed: {hr:#x}")

            hr = _com_call(ac_ptr, 10, ctypes.c_long, [])
            if hr != 0:
                raise OSError(f"Start failed: {hr:#x}")

            step = max(1, rate // 8000)
            eff_rate = rate / step

            alpha_low = 1.0 - math.exp(-2.0 * math.pi * 220.0 / eff_rate)
            alpha_mid = 1.0 - math.exp(-2.0 * math.pi * 2200.0 / eff_rate)

            lp_low = lp_mid = 0.0
            bass_env = mid_env = treb_env = vol_env = 0.0
            bass_avg = 0.05

            data_ptr = ctypes.c_void_p()
            num_frames = wt.UINT(0)
            flags = wt.DWORD(0)
            pkt_len = wt.UINT(0)

            with self._lock:
                self._levels.active = True

            while self._running:
                hr = _com_call(
                    cap_ptr,
                    5,
                    ctypes.c_long,
                    [ctypes.POINTER(wt.UINT)],
                    ctypes.byref(pkt_len),
                )
                if hr != 0:
                    break

                if pkt_len.value == 0:
                    bass_env *= 0.86
                    mid_env *= 0.86
                    treb_env *= 0.86
                    vol_env *= 0.86
                    with self._lock:
                        self._levels = AudioLevels(
                            bass=bass_env,
                            mid=mid_env,
                            treble=treb_env,
                            volume=vol_env,
                            beat=0.0,
                            active=True,
                        )
                    time.sleep(0.015)
                    continue

                sum_b = sum_m = sum_t = sum_v = 0.0
                n_samples = 0

                while pkt_len.value > 0 and self._running:
                    hr = _com_call(
                        cap_ptr,
                        3,
                        ctypes.c_long,
                        [
                            ctypes.POINTER(ctypes.c_void_p),
                            ctypes.POINTER(wt.UINT),
                            ctypes.POINTER(wt.DWORD),
                            ctypes.c_void_p,
                            ctypes.c_void_p,
                        ],
                        ctypes.byref(data_ptr),
                        ctypes.byref(num_frames),
                        ctypes.byref(flags),
                        None,
                        None,
                    )
                    if hr != 0:
                        break

                    frames = num_frames.value
                    if frames > 0 and not (flags.value & AUDCLNT_BUFFERFLAGS_SILENT) and data_ptr.value:
                        byte_len = frames * block_align
                        raw = ctypes.string_at(data_ptr.value, byte_len)
                        if bits == 32:
                            for f_idx in range(0, frames, step):
                                off = f_idx * block_align
                                if channels >= 2:
                                    l, r = struct.unpack_from("<ff", raw, off)
                                    x = 0.5 * (l + r)
                                else:
                                    (x,) = struct.unpack_from("<f", raw, off)
                                lp_low += alpha_low * (x - lp_low)
                                lp_mid += alpha_mid * (x - lp_mid)
                                bass_s = lp_low
                                mid_s = lp_mid - lp_low
                                treb_s = x - lp_mid
                                sum_b += bass_s * bass_s
                                sum_m += mid_s * mid_s
                                sum_t += treb_s * treb_s
                                sum_v += x * x
                                n_samples += 1
                        elif bits == 16:
                            inv = 1.0 / 32768.0
                            for f_idx in range(0, frames, step):
                                off = f_idx * block_align
                                if channels >= 2:
                                    l, r = struct.unpack_from("<hh", raw, off)
                                    x = 0.5 * (l + r) * inv
                                else:
                                    (s,) = struct.unpack_from("<h", raw, off)
                                    x = s * inv
                                lp_low += alpha_low * (x - lp_low)
                                lp_mid += alpha_mid * (x - lp_mid)
                                bass_s = lp_low
                                mid_s = lp_mid - lp_low
                                treb_s = x - lp_mid
                                sum_b += bass_s * bass_s
                                sum_m += mid_s * mid_s
                                sum_t += treb_s * treb_s
                                sum_v += x * x
                                n_samples += 1

                    _com_call(cap_ptr, 4, ctypes.c_long, [wt.UINT], frames)

                    hr = _com_call(
                        cap_ptr,
                        5,
                        ctypes.c_long,
                        [ctypes.POINTER(wt.UINT)],
                        ctypes.byref(pkt_len),
                    )
                    if hr != 0:
                        break

                if n_samples > 0:
                    rms_b = math.sqrt(sum_b / n_samples)
                    rms_m = math.sqrt(sum_m / n_samples)
                    rms_t = math.sqrt(sum_t / n_samples)
                    rms_v = math.sqrt(sum_v / n_samples)

                    cur_max = max(rms_v, rms_b * 1.1)
                    if cur_max > self._agc_peak:
                        self._agc_peak = self._agc_peak * 0.7 + cur_max * 0.3
                    else:
                        self._agc_peak = max(0.05, self._agc_peak * 0.996)

                    norm = 1.0 / max(0.05, self._agc_peak * 1.35)
                    nb = min(1.0, rms_b * norm * 1.45)
                    nm = min(1.0, rms_m * norm * 1.65)
                    nt = min(1.0, rms_t * norm * 2.20)
                    nv = min(1.0, rms_v * norm * 1.25)

                    bass_env = nb if nb > bass_env else bass_env * 0.75 + nb * 0.25
                    mid_env = nm if nm > mid_env else mid_env * 0.75 + nm * 0.25
                    treb_env = nt if nt > treb_env else treb_env * 0.72 + nt * 0.28
                    vol_env = nv if nv > vol_env else vol_env * 0.78 + nv * 0.22

                    beat = max(0.0, min(1.0, (bass_env - bass_avg * 1.25) * 3.5))
                    bass_avg = bass_avg * 0.94 + bass_env * 0.06

                    with self._lock:
                        self._levels = AudioLevels(
                            bass=bass_env,
                            mid=mid_env,
                            treble=treb_env,
                            volume=vol_env,
                            beat=beat,
                            active=True,
                        )
                time.sleep(0.012)

            _com_call(ac_ptr, 11, ctypes.c_long, [])
        finally:
            if pwfx:
                _ole32.CoTaskMemFree(pwfx)
            _com_release(cap_ptr)
            _com_release(ac_ptr)
            _com_release(dev_ptr)
            _com_release(enum_ptr)
