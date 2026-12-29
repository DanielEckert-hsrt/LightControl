"""Regression tests for HID timeout handling and lock-free status queries."""

from __future__ import annotations

import threading
import unittest
from unittest import mock

import hid_controller as hc
import main as lc_main
from config import AppConfig


class TestHIDStability(unittest.TestCase):
    def test_is_connected_does_not_block_while_hid_lock_is_held(self) -> None:
        ctrl = hc.RobobloqController()
        ctrl._handle = 1234
        ctrl._connected = True

        entered = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with ctrl._lock:
                entered.set()
                release.wait(timeout=2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        self.assertTrue(entered.wait(timeout=1.0))

        result: list[bool] = []
        reader = threading.Thread(target=lambda: result.append(ctrl.is_connected), daemon=True)
        reader.start()
        reader.join(timeout=0.5)
        release.set()
        holder.join(timeout=1.0)

        self.assertFalse(reader.is_alive(), "is_connected blocked while _lock was held")
        self.assertEqual(result, [True])

    def test_read_device_info_retries_and_times_out_cleanly(self) -> None:
        ctrl = hc.RobobloqController()
        ctrl._handle = 42
        sent: list[bytes] = []

        with (
            mock.patch.object(hc._hid, "HidD_FlushQueue", return_value=1),
            mock.patch.object(ctrl, "_send_raw_frame", side_effect=lambda f: sent.append(f)),
            mock.patch.object(ctrl, "_read_report", side_effect=TimeoutError("HID read timed out")),
        ):
            with self.assertRaises(TimeoutError):
                ctrl.read_device_info(timeout_ms=50, attempts=2)

        self.assertEqual(len(sent), 2, "Expected read_device_info to retry once on timeout")

    def test_get_full_snapshot_does_not_hold_service_lock_during_live_state(self) -> None:
        svc = object.__new__(lc_main.LightControlService)
        svc.config = AppConfig()
        svc._lock = threading.RLock()

        lock_free_observed = False

        class _Engine:
            monitors = []

            def get_live_state(self) -> dict:
                nonlocal lock_free_observed
                acquired = threading.Event()

                def probe() -> None:
                    if svc._lock.acquire(blocking=False):
                        acquired.set()
                        svc._lock.release()

                t = threading.Thread(target=probe, daemon=True)
                t.start()
                t.join(timeout=0.5)
                lock_free_observed = acquired.is_set()
                return {"connected": False}

        svc.engine = _Engine()  # type: ignore[assignment]
        with (
            mock.patch.object(lc_main, "startup_shortcut_path") as mock_startup,
            mock.patch.object(lc_main, "desktop_shortcut_path") as mock_desktop,
        ):
            mock_startup.return_value.exists.return_value = True
            mock_desktop.return_value.exists.return_value = True
            snap = svc.get_full_snapshot()

        self.assertTrue(lock_free_observed, "svc._lock must not be held during engine.get_live_state()")
        self.assertEqual(snap["live"], {"connected": False})


if __name__ == "__main__":
    unittest.main()
