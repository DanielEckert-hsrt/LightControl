"""Profile persistence against real files in a private directory."""

import json
import tempfile
import unittest
from pathlib import Path

from config import AppConfig


class TestProfiles(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"

    def test_profile_changes_survive_reload(self) -> None:
        cfg = AppConfig.load(self.path)
        cfg.brightness = 37
        self.assertTrue(cfg.save_as_profile("Abendlicht"))
        cfg = AppConfig.load(self.path)
        self.assertEqual(cfg.profiles["Abendlicht"]["brightness"], 37)
        self.assertTrue(cfg.rename_profile("Abendlicht", "Spät"))
        cfg = AppConfig.load(self.path)
        self.assertNotIn("Abendlicht", cfg.profiles)
        self.assertEqual(cfg.active_profile, "Spät")
        self.assertTrue(cfg.apply_profile("Ambilight Gaming"))
        cfg = AppConfig.load(self.path)
        self.assertEqual(cfg.mode, "ambilight")
        self.assertTrue(cfg.apply_profile("Spät"))
        cfg = AppConfig.load(self.path)
        self.assertEqual(cfg.brightness, 37)
        self.assertTrue(cfg.delete_profile("Spät"))
        cfg = AppConfig.load(self.path)
        self.assertNotIn("Spät", cfg.profiles)
        self.assertIn(cfg.active_profile, cfg.profiles)

    def test_device_sync_keeps_monitor_opt_in_out_of_profiles_and_settings(self) -> None:
        cfg = AppConfig.load(self.path)
        self.assertFalse(cfg.sync_enabled)
        monitor = cfg.snapshot_profile_data()
        cfg.sync_enabled = cfg.sync_monitor = True
        cfg.sync_brightness = 42
        cfg.sync_effect = "fade"
        cfg.sync_color_b = "#ff9900"
        self.assertTrue(cfg.save_as_profile("Lesen"))
        self.assertEqual(cfg.profiles["Lesen"], monitor)
        self.assertNotIn("sync_monitor", json.loads(self.path.read_text(encoding="utf-8")))
        restored = AppConfig.load(self.path)
        self.assertFalse(restored.sync_monitor)
        self.assertTrue(restored.sync_enabled)
        self.assertEqual(restored.sync_brightness, 42)
        self.assertEqual((restored.sync_effect, restored.sync_color_b), ("fade", "#ff9900"))
        self.assertTrue(cfg.apply_profile("Lesen"))
        self.assertFalse(cfg.sync_monitor)
        self.assertTrue(cfg.sync_enabled)

    def test_legacy_music_settings_and_invalid_colors_keep_valid_preferences(self) -> None:
        self.path.write_text('{"sync_music":true,"brightness":61}', encoding="utf-8")
        cfg = AppConfig.load(self.path)
        self.assertEqual(cfg.sync_effect, "rainbow")
        self.assertTrue(cfg.sync_music)
        cfg.sync_color = "invalid"
        cfg.sync_effect = "solid"
        self.assertTrue(cfg.save())
        restored = AppConfig.load(self.path)
        self.assertEqual(restored.sync_color, AppConfig.sync_color)
        self.assertEqual((restored.brightness, restored.sync_effect), (61, "solid"))

    def test_failed_write_preserves_file_and_can_be_retried(self) -> None:
        cfg = AppConfig.load(self.path)
        original = self.path.read_bytes()
        blocked = self.path.with_suffix(".tmp")
        blocked.mkdir()
        self.assertFalse(cfg.save_as_profile("Unveröffentlicht"))
        self.assertTrue(cfg.to_dict()["save_failed"])
        self.assertEqual(self.path.read_bytes(), original)
        blocked.rmdir()
        self.assertTrue(cfg.save())
        self.assertFalse(cfg.to_dict()["save_failed"])
        self.assertIn("Unveröffentlicht", AppConfig.load(self.path).profiles)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("save_failed", saved)
        self.assertNotIn("_path", saved)
