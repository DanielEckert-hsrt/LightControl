"""Pure-Win32 Windows System Tray icon & Session Lock listener with dynamic Profile menu."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from pathlib import Path
from typing import Callable, List, Optional

_user32 = ctypes.windll.user32
_shell32 = ctypes.windll.shell32
_kernel32 = ctypes.windll.kernel32
try:
    _wtsapi32 = ctypes.windll.wtsapi32
except Exception:
    _wtsapi32 = None

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST = 0x0218
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_WTSSESSION_CHANGE = 0x02B1

PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012

WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0

NIM_ADD = 0x00000000
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

ID_OPEN = 1001
ID_TOGGLE_POWER = 1002
ID_PROFILE_BASE = 2000
ID_EXIT = 1099


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HICON),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uTimeoutOrVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wt.HICON),
    ]


_user32.DefWindowProcW.restype = LRESULT
_user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
_user32.CreateWindowExW.restype = wt.HWND
_user32.CreateWindowExW.argtypes = [
    wt.DWORD,
    wt.LPCWSTR,
    wt.LPCWSTR,
    wt.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.HWND,
    wt.HMENU,
    wt.HINSTANCE,
    ctypes.c_void_p,
]
_user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.DestroyWindow.argtypes = [wt.HWND]
_user32.CreatePopupMenu.restype = wt.HMENU
_user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
_user32.TrackPopupMenu.argtypes = [
    wt.HMENU,
    wt.UINT,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.HWND,
    ctypes.c_void_p,
]
_user32.DestroyMenu.argtypes = [wt.HMENU]
_user32.SetForegroundWindow.argtypes = [wt.HWND]
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
_user32.LoadImageW.restype = wt.HANDLE
_user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
_user32.DestroyIcon.argtypes = [wt.HICON]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.PostQuitMessage.argtypes = [ctypes.c_int]
_shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
_kernel32.GetModuleHandleW.restype = wt.HMODULE
_kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
_kernel32.SetProcessShutdownParameters.argtypes = [wt.DWORD, wt.DWORD]
if _wtsapi32 is not None:
    _wtsapi32.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
    _wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wt.HWND]


class SystemTrayController:
    """Manages the Windows system tray icon, dynamic profile menu, and lock listener."""

    def __init__(
        self,
        ico_path: Path,
        on_open: Callable[[], None],
        on_toggle_power: Callable[[], None],
        get_profiles: Callable[[], tuple[List[str], str, bool]],
        on_select_profile: Callable[[str], None],
        on_exit: Callable[[], None],
        on_session_lock: Callable[[bool], None],
        on_system_shutdown: Optional[Callable[[], None]] = None,
        on_system_suspend: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._ico_path = ico_path
        self._on_open = on_open
        self._on_toggle_power = on_toggle_power
        self._get_profiles = get_profiles
        self._on_select_profile = on_select_profile
        self._on_exit = on_exit
        self._on_session_lock = on_session_lock
        self._on_system_shutdown = on_system_shutdown
        self._on_system_suspend = on_system_suspend

        self._hwnd: Optional[int] = None
        self._hicon: Optional[int] = None
        self._thread: Optional[threading.Thread] = None
        self._wndproc_ref = WNDPROC(self._wndproc)
        self._nid: Optional[_NOTIFYICONDATAW] = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run_message_loop, name="Win32Tray", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if self._hwnd:
            try:
                _user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _show_menu(self, hwnd: int) -> None:
        profiles, active, power_on = self._get_profiles()
        menu = _user32.CreatePopupMenu()
        _user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "LightControl öffnen")
        _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        _user32.AppendMenuW(
            menu,
            MF_STRING | (MF_CHECKED if power_on else 0),
            ID_TOGGLE_POWER,
            "LEDs eingeschaltet",
        )
        _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

        for idx, pname in enumerate(profiles[:30]):
            flags = MF_STRING | (MF_CHECKED if pname == active else 0)
            _user32.AppendMenuW(menu, flags, ID_PROFILE_BASE + idx, pname)

        _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        _user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "Komplett beenden")

        pt = wt.POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        _user32.SetForegroundWindow(hwnd)
        cmd = _user32.TrackPopupMenu(
            menu,
            TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD,
            pt.x,
            pt.y,
            0,
            hwnd,
            None,
        )
        _user32.DestroyMenu(menu)

        if cmd == ID_OPEN:
            self._on_open()
        elif cmd == ID_TOGGLE_POWER:
            self._on_toggle_power()
        elif ID_PROFILE_BASE <= cmd < ID_PROFILE_BASE + len(profiles):
            self._on_select_profile(profiles[cmd - ID_PROFILE_BASE])
        elif cmd == ID_EXIT:
            self._on_exit()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self._on_open()
                return 0
            if lparam == WM_RBUTTONUP:
                self._show_menu(hwnd)
                return 0
        elif msg == WM_WTSSESSION_CHANGE:
            if wparam == WTS_SESSION_LOCK:
                self._on_session_lock(True)
            elif wparam == WTS_SESSION_UNLOCK:
                self._on_session_lock(False)
            return 0
        elif msg == WM_QUERYENDSESSION:
            # Turn off LEDs immediately and synchronously before Windows tears down USB/HID
            if self._on_system_shutdown is not None:
                try:
                    self._on_system_shutdown()
                except Exception:
                    pass
            return 1  # TRUE: allow Windows shutdown/restart/logoff to proceed
        elif msg == WM_ENDSESSION:
            if wparam:
                if self._on_system_shutdown is not None:
                    try:
                        self._on_system_shutdown()
                    except Exception:
                        pass
                self._on_exit()
            else:
                # Shutdown was cancelled by user -> restore lighting state
                if self._on_system_suspend is not None:
                    try:
                        self._on_system_suspend(False)
                    except Exception:
                        pass
            return 0
        elif msg == WM_POWERBROADCAST:
            if wparam == PBT_APMSUSPEND:
                if self._on_system_suspend is not None:
                    try:
                        self._on_system_suspend(True)
                    except Exception:
                        pass
                return 1
            if wparam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                if self._on_system_suspend is not None:
                    try:
                        self._on_system_suspend(False)
                    except Exception:
                        pass
                return 1
            return 1
        elif msg == WM_CLOSE:
            if self._nid is not None:
                _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                self._nid = None
            if _wtsapi32 is not None:
                try:
                    _wtsapi32.WTSUnRegisterSessionNotification(hwnd)
                except Exception:
                    pass
            _user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run_message_loop(self) -> None:
        # Request early shutdown notification so HID turn_off finishes before USB teardown
        try:
            _kernel32.SetProcessShutdownParameters(0x3FF, 0)
        except Exception:
            pass
        hinst = _kernel32.GetModuleHandleW(None)
        class_name = f"LightControlTrayV2_{id(self)}"

        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(wc)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        _user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = _user32.CreateWindowExW(
            0, class_name, "LightControlTray", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        self._hwnd = hwnd

        self._hicon = _user32.LoadImageW(
            None,
            str(self._ico_path),
            IMAGE_ICON,
            32,
            32,
            LR_LOADFROMFILE,
        )

        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(nid)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon
        nid.szTip = "LightControl – Monitor LED"
        self._nid = nid
        _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        if _wtsapi32 is not None:
            try:
                _wtsapi32.WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION)
            except Exception:
                pass

        msg = wt.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

        if self._hicon:
            _user32.DestroyIcon(self._hicon)
            self._hicon = None
        self._hwnd = None
