"""LightControl – Standalone Native Windows Desktop App (pywebview + Win32 Tray + HID).

Runs completely inside its own native Windows app window (embedded WebView2, NO Edge browser window)
with its own custom taskbar & titlebar icon, local-only loopback API (127.0.0.1),
and single-instance Desktop/Tray activation.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import webview

from config import APP_DIR, AppConfig, PROFILE_KEYS, valid_sync_setting
from effects_engine import LightingEngine, kelvin_to_rgb
from icon_gen import generate_icon_files
from tray_icon import SystemTrayController

HOST = "127.0.0.1"
PORT = 47821
MAX_JSON_BODY_BYTES = 64 * 1024
APP_TITLE = "LightControl – Monitor LED"
APP_USER_MODEL_ID = "LightControl.MonitorLED.DesktopApp"
RESOURCE_DIR = Path(__file__).resolve().parent
UI_DIR = RESOURCE_DIR / "ui"
ICO_PATH = RESOURCE_DIR / "lightcontrol.ico"
PNG_ICON_PATH = UI_DIR / "icon.png"

_user32 = ctypes.windll.user32
_shell32 = ctypes.windll.shell32
_dwmapi = getattr(ctypes.windll, "dwmapi", None)

_user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
_user32.SetForegroundWindow.argtypes = [wt.HWND]
_user32.IsIconic.argtypes = [wt.HWND]
_user32.FindWindowW.restype = wt.HWND
_user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
_user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.LoadImageW.restype = wt.HANDLE
_user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
_shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wt.LPCWSTR]

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
DWMWA_USE_IMMERSIVE_DARK_MODE = 20


def apply_native_window_chrome(ico_path: Path) -> None:
    """Apply custom .ico (titlebar + taskbar) and Windows 11 dark titlebar to our app window."""
    hwnd = _user32.FindWindowW(None, APP_TITLE)
    if not hwnd:
        return
    hicon_big = _user32.LoadImageW(None, str(ico_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
    hicon_sm = _user32.LoadImageW(None, str(ico_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
    if hicon_big:
        _user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
    if hicon_sm:
        _user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_sm)
    if _dwmapi is not None:
        try:
            dark = ctypes.c_int(1)
            _dwmapi.DwmSetWindowAttribute(
                wt.HWND(hwnd),
                wt.DWORD(DWMWA_USE_IMMERSIVE_DARK_MODE),
                ctypes.byref(dark),
                ctypes.sizeof(dark),
            )
        except Exception:
            pass


def bring_native_window_front() -> None:
    hwnd = _user32.FindWindowW(None, APP_TITLE)
    if hwnd:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            _user32.ShowWindow(hwnd, 5)  # SW_SHOW
        _user32.SetForegroundWindow(hwnd)


@functools.lru_cache(maxsize=1)
def desktop_shortcut_path() -> Path:
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", '[Environment]::GetFolderPath("Desktop")'],
            text=True,
            creationflags=0x08000000,
        ).strip()
        if out and Path(out).exists():
            return Path(out) / "LightControl.lnk"
    except Exception:
        pass
    return Path.home() / "Desktop" / "LightControl.lnk"


def startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", str(Path.home()))
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "LightControl.lnk"


def create_windows_shortcut(lnk_path: Path, args: str = "") -> None:
    if not ICO_PATH.exists():
        UI_DIR.mkdir(parents=True, exist_ok=True)
        generate_icon_files(ICO_PATH, PNG_ICON_PATH)
    target = Path(sys.executable)
    arg_str = args
    if not getattr(sys, "frozen", False):
        pythonw = target.with_name("pythonw.exe")
        if pythonw.exists():
            target = pythonw
        arg_str = f'"{APP_DIR / "main.py"}"' + (f" {args}" if args else "")

    def esc(s: str) -> str:
        return s.replace("'", "''")

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{esc(str(lnk_path))}'); "
        f"$s.TargetPath = '{esc(str(target))}'; "
        f"$s.Arguments = '{esc(arg_str)}'; "
        f"$s.WorkingDirectory = '{esc(str(APP_DIR))}'; "
        f"$s.IconLocation = '{esc(str(ICO_PATH))},0'; "
        "$s.Description = 'LightControl – Monitor LED & Ambilight'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        check=True,
        creationflags=0x08000000,
    )


class LightControlService:
    def __init__(self) -> None:
        UI_DIR.mkdir(parents=True, exist_ok=True)
        if not ICO_PATH.exists() or not PNG_ICON_PATH.exists():
            generate_icon_files(ICO_PATH, PNG_ICON_PATH)

        # Clean up legacy Edge profile folder if it exists
        old_edge = APP_DIR / ".edge_app_profile"
        if old_edge.exists():
            shutil.rmtree(old_edge, ignore_errors=True)

        self.config = AppConfig.load()
        self.engine = LightingEngine(self.config)
        self._lock = threading.RLock()
        self.is_quitting = False
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._http_thread: Optional[threading.Thread] = None
        self._window: Optional[webview.Window] = None

        self.tray = SystemTrayController(
            ico_path=ICO_PATH,
            on_open=self.show_window,
            on_toggle_power=self.toggle_power,
            get_profiles=self._get_tray_profiles,
            on_select_profile=self.apply_profile,
            on_exit=self.request_shutdown,
            on_session_lock=self.engine.set_session_locked,
            on_system_shutdown=self.engine.handle_system_shutdown,
            on_system_suspend=self.engine.set_system_suspended,
        )

    def _get_tray_profiles(self):
        with self._lock:
            return (
                self.config.profile_names(),
                self.config.active_profile,
                self.config.power_on,
            )

    def show_window(self) -> None:
        win = self._window
        if win is not None:
            try:
                win.show()
                win.restore()
            except Exception:
                pass
            threading.Timer(0.08, lambda: (apply_native_window_chrome(ICO_PATH), bring_native_window_front())).start()

    def toggle_power(self) -> dict:
        with self._lock:
            self.config.power_on = not self.config.power_on
            self.engine.invalidate_cache()
            self.config.save()
            return self.config.to_dict()

    def apply_profile(self, name: str) -> bool | None:
        with self._lock:
            ok = self.config.apply_profile(name)
            if ok is not None:
                self.engine.invalidate_cache()
            return ok

    def update_config(self, patch: dict[str, Any]) -> dict:
        with self._lock:
            cfg = self.config
            if "kelvin" in patch and not any(k in patch for k in ("static_r", "static_g", "static_b")):
                k = int(patch["kelvin"])
                r, g, b = kelvin_to_rgb(k)
                patch["static_r"], patch["static_g"], patch["static_b"] = r, g, b

            valid_fields = (set(AppConfig.__dataclass_fields__) - {"profiles"}) | {"sync_monitor"}
            profile_touched = False
            for k, v in patch.items():
                if k in valid_fields and valid_sync_setting(k, v):
                    cur = getattr(cfg, k)
                    try:
                        if k in {"sync_monitor", "sync_music", "sync_enabled"}:
                            if not isinstance(v, bool):
                                continue
                        elif isinstance(cur, bool):
                            v = bool(v)
                        elif isinstance(cur, int):
                            v = int(round(float(v)))
                        elif isinstance(cur, float):
                            v = float(v)
                        elif isinstance(cur, str):
                            v = str(v)
                    except (ValueError, TypeError, OverflowError):
                        continue
                    if k == "sync_period":
                        v = max(3, min(60, v))
                    elif k == "sync_brightness":
                        v = max(1, min(100, v))
                    elif k == "sync_sensitivity":
                        v = max(0.3, min(4.0, v))
                    setattr(cfg, k, v)
                    if k in PROFILE_KEYS:
                        profile_touched = True

            if not cfg.sync_enabled or "mode" in patch:
                cfg.sync_monitor = False
            if profile_touched:
                cfg.sync_active_profile_if_enabled()

            if any(not key.startswith("sync_") for key in patch):
                self.engine.invalidate_cache()
            cfg.save()
            return cfg.to_dict()

    def get_full_snapshot(self) -> dict:
        with self._lock:
            cfg_dict = self.config.to_dict()
        return {
            "config": cfg_dict,
            "live": self.engine.get_live_state(),
            "monitors": [m.to_dict() for m in self.engine.monitors],
            "system": {
                "autostart": startup_shortcut_path().exists(),
                "desktop_shortcut": desktop_shortcut_path().exists(),
                "app_dir": str(APP_DIR),
            },
        }

    def request_shutdown(self) -> None:
        if self.is_quitting:
            return
        self.is_quitting = True
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
        if self._httpd is not None:
            threading.Thread(target=self._httpd.shutdown, daemon=True).start()

    def _make_handler(self):
        svc = self
        allowed_hosts = {f"{HOST}:{PORT}", f"localhost:{PORT}"}
        allowed_origins = {f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _is_request_allowed(self, is_mutation: bool) -> bool:
                # 1. Strict Host check prevents DNS-rebinding attacks against localhost
                host = (self.headers.get("Host") or "").strip().lower()
                if host not in allowed_hosts:
                    return False
                if not is_mutation:
                    return True
                # 2. Strict Origin / Referer / Sec-Fetch-Site check prevents cross-site CSRF from browsers
                origin = (self.headers.get("Origin") or "").strip().lower()
                if origin and origin not in allowed_origins:
                    return False
                referer = (self.headers.get("Referer") or "").strip().lower()
                if referer and not any(referer.startswith(o + "/") or referer == o for o in allowed_origins):
                    return False
                fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if fetch_site and fetch_site not in ("same-origin", "none"):
                    return False
                # Require at least one explicit same-origin signal on mutations
                if not (origin or referer or fetch_site == "same-origin"):
                    return False
                return True

            def _send_json(self, payload: Any, status: int = 200) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def _send_profile_result(self, saved: bool | None) -> None:
                self._send_json({"ok": saved is True, "rejected": saved is None, "config": svc.config.to_dict()})

            def _read_json(self) -> dict:
                n = int(self.headers.get("Content-Length", "0"))
                if n <= 0:
                    return {}
                if n > MAX_JSON_BODY_BYTES:
                    raise OverflowError("JSON payload too large")
                return json.loads(self.rfile.read(n).decode("utf-8"))

            def do_GET(self) -> None:
                if not self._is_request_allowed(is_mutation=False):
                    self.send_error(403, "Forbidden")
                    return
                path = self.path.split("?", 1)[0]
                if path == "/" or path == "/index.html":
                    html = (UI_DIR / "index.html").read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(html)
                elif path == "/icon.png" or path == "/favicon.ico":
                    target = PNG_ICON_PATH if path == "/icon.png" else ICO_PATH
                    ctype = "image/png" if path == "/icon.png" else "image/x-icon"
                    data = target.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif path == "/api/state":
                    self._send_json(svc.get_full_snapshot())
                elif path == "/api/live":
                    self._send_json(
                        {
                            "live": svc.engine.get_live_state(),
                            "power_on": svc.config.power_on,
                            "sync_monitor": svc.config.sync_monitor,
                            "mode": svc.config.mode,
                            "active_profile": svc.config.active_profile,
                            "profile_dirty": svc.config.is_profile_dirty(),
                            "save_failed": svc.config.save_failed,
                        }
                    )
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                if not self._is_request_allowed(is_mutation=True):
                    self.send_error(403, "Forbidden")
                    return
                path = self.path.split("?", 1)[0]
                try:
                    body = self._read_json()
                except OverflowError:
                    self.send_error(413, "Payload Too Large")
                    return
                except Exception:
                    body = {}

                if path == "/api/config":
                    cfg = svc.update_config(body)
                    self._send_json({"ok": not cfg["save_failed"], "config": cfg})
                elif path == "/api/power/toggle":
                    cfg = svc.toggle_power()
                    self._send_json({"ok": not cfg["save_failed"], "config": cfg})
                elif path == "/api/profiles/apply":
                    name = str(body.get("name", ""))
                    ok = svc.apply_profile(name)
                    self._send_profile_result(ok)
                elif path == "/api/profiles/save":
                    name = str(body.get("name", "")).strip() or svc.config.active_profile
                    with svc._lock:
                        ok = svc.config.save_as_profile(name)
                    self._send_profile_result(ok)
                elif path == "/api/profiles/rename":
                    old_n = str(body.get("old_name", ""))
                    new_n = str(body.get("new_name", ""))
                    with svc._lock:
                        ok = svc.config.rename_profile(old_n, new_n)
                    self._send_profile_result(ok)
                elif path == "/api/profiles/delete":
                    name = str(body.get("name", ""))
                    with svc._lock:
                        ok = svc.config.delete_profile(name)
                    self._send_profile_result(ok)
                elif path == "/api/security/disable_url":
                    ok = svc.engine.disable_url_keyboard()
                    self._send_json({"ok": ok, "config": svc.config.to_dict()})
                elif path == "/api/monitors/refresh":
                    mons = svc.engine.refresh_monitors()
                    self._send_json({"ok": True, "monitors": [m.to_dict() for m in mons]})
                elif path == "/api/system/desktop_shortcut":
                    create_windows_shortcut(desktop_shortcut_path())
                    self._send_json({"ok": True, "path": str(desktop_shortcut_path())})
                elif path == "/api/system/autostart":
                    lnk = startup_shortcut_path()
                    enable = bool(body.get("enable", not lnk.exists()))
                    if enable:
                        create_windows_shortcut(lnk, args="--tray")
                    elif lnk.exists():
                        lnk.unlink()
                    self._send_json({"ok": True, "autostart": lnk.exists()})
                elif path == "/api/open_ui":
                    threading.Thread(target=svc.show_window, daemon=True).start()
                    self._send_json({"ok": True})
                elif path == "/api/quit":
                    self._send_json({"ok": True})
                    threading.Timer(0.05, svc.request_shutdown).start()
                else:
                    self.send_error(404)

        return Handler

    def run(self, start_in_tray: bool = False) -> None:
        # Set dedicated AppUserModelID so Windows Taskbar uses OUR custom icon (not Python/Edge)
        try:
            _shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass

        self._httpd = ThreadingHTTPServer((HOST, PORT), self._make_handler())
        self._httpd.daemon_threads = True
        self._http_thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True
        )
        self._http_thread.start()

        self.engine.start()
        self.tray.start()

        self._window = webview.create_window(
            APP_TITLE,
            url=f"http://{HOST}:{PORT}/",
            width=1020,
            height=760,
            min_size=(840, 620),
            background_color="#0b0e14",
            hidden=start_in_tray,
        )

        def _on_closing():
            if not self.is_quitting:
                self._window.hide()
                return False  # Cancel close -> stay alive in system tray!
            return True

        def _on_shown():
            apply_native_window_chrome(ICO_PATH)
            threading.Timer(0.25, lambda: apply_native_window_chrome(ICO_PATH)).start()

        self._window.events.closing += _on_closing
        self._window.events.shown += _on_shown

        try:
            webview.start(
                func=lambda: None if start_in_tray else threading.Timer(0.3, lambda: (apply_native_window_chrome(ICO_PATH), bring_native_window_front())).start(),
                gui="edgechromium",
                private_mode=False,
                storage_path=str(APP_DIR / ".webview_cache"),
                icon=str(ICO_PATH),
            )
        finally:
            self.is_quitting = True
            self.tray.stop()
            self.engine.stop()
            if self._httpd is not None:
                self._httpd.shutdown()
            self.config.save()


def notify_existing_instance(open_ui: bool = True) -> bool:
    """If LightControl is already running on localhost, bring its native window to front."""
    try:
        endpoint = "/api/open_ui" if open_ui else "/api/live"
        headers = {"Content-Type": "application/json"}
        if open_ui:
            headers["Origin"] = f"http://{HOST}:{PORT}"
        req = urllib.request.Request(
            f"http://{HOST}:{PORT}{endpoint}",
            data=b"{}" if open_ui else None,
            method="POST" if open_ui else "GET",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=0.6) as resp:
            return resp.status == 200
    except Exception:
        return False


if __name__ == "__main__":
    start_in_tray = "--tray" in sys.argv
    if notify_existing_instance(open_ui=not start_in_tray):
        sys.exit(0)
    LightControlService().run(start_in_tray=start_in_tray)
