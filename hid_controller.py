"""Pure-Python Windows HID driver for Robobloq / QuikLight USB LED controllers (VID 1A86 : PID FE07).

Uses only native Windows DLLs (setupapi.dll, hid.dll, kernel32.dll) via ctypes.
Zero third-party drivers or packages required.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

VID_TARGET = 0x1A86
PID_TARGET = 0xFE07
USAGE_PAGE_VENDOR = 0xFF00
USAGE_VENDOR = 0x0001
# Robobloq 1A86:FE07 hardware buffer limit is ~34 segments (177 bytes / 3 HID reports).
# Keeping SC frames <= 32 segments prevents the controller from silently dropping frames!
MAX_SC_RANGES = 32

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.USHORT),
        ("NumberInputButtonCaps", wt.USHORT),
        ("NumberInputValueCaps", wt.USHORT),
        ("NumberInputDataIndices", wt.USHORT),
        ("NumberOutputButtonCaps", wt.USHORT),
        ("NumberOutputValueCaps", wt.USHORT),
        ("NumberOutputDataIndices", wt.USHORT),
        ("NumberFeatureButtonCaps", wt.USHORT),
        ("NumberFeatureValueCaps", wt.USHORT),
        ("NumberFeatureDataIndices", wt.USHORT),
    ]


_setupapi = ctypes.windll.setupapi
_hid = ctypes.windll.hid
_kernel32 = ctypes.windll.kernel32

_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_GUID),
    wt.LPCWSTR,
    ctypes.c_void_p,
    wt.DWORD,
]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.POINTER(_GUID),
    wt.DWORD,
    ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p,
    ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
    ctypes.c_void_p,
]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

_kernel32.CreateFileW.restype = ctypes.c_void_p
_kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR,
    wt.DWORD,
    wt.DWORD,
    ctypes.c_void_p,
    wt.DWORD,
    wt.DWORD,
    ctypes.c_void_p,
]
_kernel32.WriteFile.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
    ctypes.c_void_p,
]
_kernel32.ReadFile.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.DWORD,
    ctypes.POINTER(wt.DWORD),
    ctypes.c_void_p,
]
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
_hid.HidD_GetAttributes.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDD_ATTRIBUTES)]
_hid.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidD_FlushQueue.argtypes = [ctypes.c_void_p]


@dataclass
class DeviceInfo:
    model: int
    device_id_hex: str
    display_inches: int
    led_count: int
    uuid_hex: str
    brightness: int
    firmware: str


def remap_color(r: int, g: int, b: int, order: str) -> Tuple[int, int, int]:
    if order == "RGB":
        return (r, g, b)
    mapping = {"R": r, "G": g, "B": b}
    return (mapping[order[0]], mapping[order[1]], mapping[order[2]])


def find_lighting_device_path() -> Optional[str]:
    """Locate the vendor-defined HID lighting interface (0xFF00 / 0x0001) of 1A86:FE07."""
    guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    hdev = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not hdev or hdev == INVALID_HANDLE_VALUE:
        return None

    try:
        idx = 0
        detail_cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while True:
            did = _SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                ctypes.c_void_p(hdev), None, ctypes.byref(guid), idx, ctypes.byref(did)
            ):
                break
            idx += 1

            req = wt.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                ctypes.c_void_p(hdev), ctypes.byref(did), None, 0, ctypes.byref(req), None
            )
            if req.value == 0:
                continue

            buf = ctypes.create_string_buffer(req.value)
            ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = detail_cb_size
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                ctypes.c_void_p(hdev), ctypes.byref(did), buf, req.value, None, None
            ):
                continue

            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if "vid_1a86&pid_fe07" not in path.lower():
                continue

            h = _kernel32.CreateFileW(
                path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None
            )
            if not h or h == INVALID_HANDLE_VALUE:
                continue
            try:
                attr = _HIDD_ATTRIBUTES()
                attr.Size = ctypes.sizeof(attr)
                if not _hid.HidD_GetAttributes(ctypes.c_void_p(h), ctypes.byref(attr)):
                    continue
                if attr.VendorID != VID_TARGET or attr.ProductID != PID_TARGET:
                    continue

                ppd = ctypes.c_void_p()
                if not _hid.HidD_GetPreparsedData(ctypes.c_void_p(h), ctypes.byref(ppd)):
                    continue
                try:
                    caps = _HIDP_CAPS()
                    _hid.HidP_GetCaps(ppd, ctypes.byref(caps))
                    if (
                        caps.UsagePage == USAGE_PAGE_VENDOR
                        and caps.Usage == USAGE_VENDOR
                        and caps.OutputReportByteLength == 65
                    ):
                        return path
                finally:
                    _hid.HidD_FreePreparsedData(ppd)
            finally:
                _kernel32.CloseHandle(ctypes.c_void_p(h))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(ctypes.c_void_p(hdev))

    return None


class RobobloqController:
    """Thread-safe HID controller for Robobloq 1A86:FE07 LED strips."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handle: Optional[int] = None
        self._path: Optional[str] = None
        self._seq: int = 2
        self.info: Optional[DeviceInfo] = None

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._handle is not None

    def connect(self) -> bool:
        with self._lock:
            self.disconnect()
            path = find_lighting_device_path()
            if not path:
                return False
            h = _kernel32.CreateFileW(
                path,
                GENERIC_READ | GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None,
                OPEN_EXISTING,
                0,
                None,
            )
            if not h or h == INVALID_HANDLE_VALUE:
                return False
            self._handle = h
            self._path = path
            _hid.HidD_FlushQueue(ctypes.c_void_p(h))
            try:
                self.info = self.read_device_info()
            except Exception:
                self.info = None
            # Stop any controller-side built-in animation so SC per-LED frames take effect immediately
            try:
                stop_frame, _ = self._build_rb_frame(0x97)
                self._send_raw_frame(stop_frame)
                time.sleep(0.015)
            except Exception:
                pass
            return True

    def disconnect(self) -> None:
        with self._lock:
            if self._handle is not None:
                try:
                    _kernel32.CloseHandle(ctypes.c_void_p(self._handle))
                except Exception:
                    pass
                self._handle = None
                self._path = None

    def _next_seq(self) -> int:
        seq = self._seq
        self._seq = 1 if self._seq >= 254 else self._seq + 1
        return seq

    def _send_raw_frame(self, frame: bytes) -> None:
        if self._handle is None:
            raise ConnectionError("Device not connected")
        written = wt.DWORD(0)
        total = len(frame)
        for offset in range(0, total, 64):
            chunk = frame[offset : offset + 64]
            out_buf = (ctypes.c_ubyte * 65)(0)
            for i, b in enumerate(chunk):
                out_buf[i + 1] = b
            ok = _kernel32.WriteFile(
                ctypes.c_void_p(self._handle), out_buf, 65, ctypes.byref(written), None
            )
            if not ok or written.value != 65:
                err = _kernel32.GetLastError()
                self.disconnect()
                raise ConnectionError(f"HID write failed (Win32 error {err})")
            if offset + 64 < total:
                time.sleep(0.001)

    def _read_report(self) -> bytes:
        if self._handle is None:
            raise ConnectionError("Device not connected")
        in_buf = (ctypes.c_ubyte * 65)()
        read_n = wt.DWORD(0)
        ok = _kernel32.ReadFile(
            ctypes.c_void_p(self._handle), in_buf, 65, ctypes.byref(read_n), None
        )
        if not ok or read_n.value < 2:
            err = _kernel32.GetLastError()
            raise ConnectionError(f"HID read failed (Win32 error {err})")
        return bytes(in_buf[1 : read_n.value])

    def _build_rb_frame(self, action: int, payload: Iterable[int] = ()) -> Tuple[bytes, int]:
        seq = self._next_seq()
        payload_bytes = bytes(payload)
        total_len = 5 + len(payload_bytes) + 1
        frame = bytearray([0x52, 0x42, total_len & 0xFF, seq, action & 0xFF])
        frame.extend(payload_bytes)
        frame.append(sum(frame) & 0xFF)
        return bytes(frame), seq

    def read_device_info(self) -> DeviceInfo:
        """Query controller hardware info (RB action 0x82)."""
        with self._lock:
            if self._handle is None:
                raise ConnectionError("Device not connected")
            _hid.HidD_FlushQueue(ctypes.c_void_p(self._handle))
            frame, seq = self._build_rb_frame(0x82)
            self._send_raw_frame(frame)
            for _ in range(5):
                raw = self._read_report()
                if len(raw) >= 24 and raw[:2] == b"RB" and raw[4] == 0x82 and raw[3] == seq:
                    model = (raw[5] << 8) | raw[6]
                    dev_id = raw[5:8].hex()
                    display_in = raw[8]
                    led_count = (raw[10] << 8) | raw[11]
                    uuid_hex = raw[12:20].hex()
                    brightness = raw[20]
                    fw = f"{raw[21]}.{raw[22]}.{raw[23]}"
                    info = DeviceInfo(
                        model=model,
                        device_id_hex=dev_id,
                        display_inches=display_in,
                        led_count=led_count,
                        uuid_hex=uuid_hex,
                        brightness=brightness,
                        firmware=fw,
                    )
                    self.info = info
                    return info
            raise TimeoutError("No valid readDeviceInfo reply received")

    def set_brightness(self, percent: int) -> None:
        """Set controller hardware brightness (1..100%). Uses RB 0x88 (safe 3..255)."""
        pct = max(1, min(100, int(percent)))
        val = max(3, min(255, int(round(pct * 2.55))))
        with self._lock:
            frame, _ = self._build_rb_frame(0x88, [val])
            self._send_raw_frame(frame)

    def disable_open_url(self) -> None:
        """Permanently disable the built-in USB keyboard URL-typing feature (RB 0x93 [0x00])."""
        with self._lock:
            frame, _ = self._build_rb_frame(0x93, [0x00])
            self._send_raw_frame(frame)

    def turn_off(self, led_count: int = 66) -> None:
        """Turn all LEDs off cleanly."""
        with self._lock:
            try:
                self.set_leds([(0, 0, 0)] * max(1, led_count))
            except Exception:
                pass
            frame, _ = self._build_rb_frame(0x97)
            self._send_raw_frame(frame)

    def set_leds(
        self, colors: List[Tuple[int, int, int]], color_order: str = "RGB"
    ) -> None:
        """Stream per-LED colors via SC frame with optimal range compression (<= 32 ranges).

        The 1A86:FE07 microcontroller has a hard segment buffer limit (~34 ranges).
        Adjacent LEDs with identical colors are merged first; if more than MAX_SC_RANGES
        remain, adjacent pairs with the smallest squared RGB error are greedily merged.
        """
        if not colors:
            return

        # 1. Exact run-length compression into [first, last, count, sr, sg, sb, energy]
        ranges: List[List[float]] = []
        n = len(colors)
        i = 0
        while i < n:
            r0, g0, b0 = colors[i]
            j = i
            while j + 1 < n and colors[j + 1] == (r0, g0, b0):
                j += 1
            cnt = j - i + 1
            sr = r0 * cnt
            sg = g0 * cnt
            sb = b0 * cnt
            energy = (sr * sr + sg * sg + sb * sb) / cnt
            ranges.append([i + 1, j + 1, cnt, sr, sg, sb, energy])
            i = j + 1

        # 2. Minimum squared-error merging until within hardware segment limit
        while len(ranges) > MAX_SC_RANGES:
            best_idx = 0
            best_cost = float("inf")
            for k in range(len(ranges) - 1):
                a = ranges[k]
                b = ranges[k + 1]
                mcnt = a[2] + b[2]
                msr = a[3] + b[3]
                msg = a[4] + b[4]
                msb = a[5] + b[5]
                m_energy = (msr * msr + msg * msg + msb * msb) / mcnt
                cost = (a[6] + b[6]) - m_energy
                if cost < best_cost:
                    best_cost = cost
                    best_idx = k
            a = ranges[best_idx]
            b = ranges[best_idx + 1]
            mcnt = a[2] + b[2]
            msr = a[3] + b[3]
            msg = a[4] + b[4]
            msb = a[5] + b[5]
            m_energy = (msr * msr + msg * msg + msb * msb) / mcnt
            ranges[best_idx] = [a[0], b[1], mcnt, msr, msg, msb, m_energy]
            del ranges[best_idx + 1]

        groups = bytearray()
        for rng in ranges:
            cnt = rng[2]
            r = int((2 * rng[3] + cnt) // (2 * cnt))
            g = int((2 * rng[4] + cnt) // (2 * cnt))
            b = int((2 * rng[5] + cnt) // (2 * cnt))
            rr, gg, bb = remap_color(
                max(0, min(255, r)),
                max(0, min(255, g)),
                max(0, min(255, b)),
                color_order,
            )
            groups.extend((int(rng[0]), rr, gg, bb, int(rng[1])))

        with self._lock:
            seq = self._next_seq()
            total_len = 6 + len(groups) + 1
            frame = bytearray(
                [0x53, 0x43, (total_len >> 8) & 0xFF, total_len & 0xFF, seq, 0x80]
            )
            frame.extend(groups)
            frame.append(sum(frame) & 0xFF)
            self._send_raw_frame(bytes(frame))
