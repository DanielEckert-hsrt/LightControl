"""Security regression tests for LightControl's local HTTP API server."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from config import AppConfig
import main as lc_main


class _DummyEngine:
    def invalidate_cache(self) -> None:
        pass


class TestLightControlHTTPSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_path = Path(self._tmpdir.name) / "settings.json"

        svc = object.__new__(lc_main.LightControlService)
        svc.config = AppConfig.load(self._cfg_path)
        svc.engine = _DummyEngine()  # type: ignore[assignment]
        svc._lock = threading.RLock()

        self._orig_port = lc_main.PORT
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), lc_main.LightControlService._make_handler(svc))
        self.port = self._srv.server_address[1]
        lc_main.PORT = self.port
        self._srv.RequestHandlerClass = lc_main.LightControlService._make_handler(svc)

        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()
        lc_main.PORT = self._orig_port
        self._tmpdir.cleanup()

    def _request(self, path: str, method: str = "GET", data: bytes | None = None, headers: dict[str, str] | None = None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers=headers or {},
        )
        return urllib.request.urlopen(req, timeout=2)

    def test_valid_same_origin_post_succeeds(self) -> None:
        with self._request(
            "/api/power/toggle",
            method="POST",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{self.port}",
                "Sec-Fetch-Site": "same-origin",
            },
        ) as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(payload["ok"])

    def test_profile_write_failure_rejection_and_retry(self) -> None:
        def post(path: str, body: dict) -> dict:
            headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
            with self._request(path, "POST", json.dumps(body).encode(), headers) as response:
                return json.load(response)

        blocked = self._cfg_path.with_suffix(".tmp")
        blocked.mkdir()
        failed = post("/api/profiles/save", {"name": "Kino"})
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["rejected"])
        self.assertTrue(failed["config"]["save_failed"])
        self.assertNotIn("Kino", AppConfig.load(self._cfg_path).profiles)

        rejected = post("/api/profiles/rename", {"old_name": "Kino", "new_name": "Ambilight Gaming"})
        self.assertFalse(rejected["ok"])
        self.assertTrue(rejected["rejected"])
        self.assertTrue(rejected["config"]["save_failed"])
        blocked.rmdir()
        retry = post("/api/config", {})
        self.assertTrue(retry["ok"])
        self.assertFalse(retry["config"]["save_failed"])
        self.assertIn("Kino", AppConfig.load(self._cfg_path).profiles)

    def test_oversized_json_body_returns_413(self) -> None:
        oversized = b'{"x":"' + (b"A" * (lc_main.MAX_JSON_BODY_BYTES + 1024)) + b'"}'
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request(
                "/api/config",
                method="POST",
                data=oversized,
                headers={
                    "Content-Type": "application/json",
                    "Origin": f"http://127.0.0.1:{self.port}",
                },
            )
        self.assertEqual(ctx.exception.code, 413)

    def test_cross_origin_post_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request(
                "/api/power/toggle",
                method="POST",
                data=b"{}",
                headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
        self.assertEqual(ctx.exception.code, 403)

    def test_foreign_referer_post_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request(
                "/api/power/toggle",
                method="POST",
                data=b"{}",
                headers={"Referer": "https://evil.example/attack", "Content-Type": "application/json"},
            )
        self.assertEqual(ctx.exception.code, 403)

    def test_cross_site_fetch_metadata_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request(
                "/api/power/toggle",
                method="POST",
                data=b"{}",
                headers={"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
            )
        self.assertEqual(ctx.exception.code, 403)

    def test_dns_rebinding_host_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request("/", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(ctx.exception.code, 403)

    def test_headerless_post_rejected(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._request(
                "/api/power/toggle",
                method="POST",
                data=b"{}",
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(ctx.exception.code, 403)

    def test_index_sets_anti_framing_headers(self) -> None:
        with self._request("/") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIn("frame-ancestors 'none'", resp.headers.get("Content-Security-Policy", ""))


if __name__ == "__main__":
    unittest.main()
