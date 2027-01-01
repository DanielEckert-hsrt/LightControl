import unittest

from config import AppConfig
from pc_sync import effect_color


class TestDeviceEffects(unittest.TestCase):
    def test_two_color_cycle_scales_both_endpoints_and_returns_to_start(self):
        cfg = AppConfig(sync_effect="fade", sync_color="#c80000", sync_color_b="#0000c8")
        self.assertEqual(effect_color(cfg, 0, 0.5), (100, 0, 0))
        self.assertEqual(effect_color(cfg, 0.25, 0.5), (50, 0, 50))
        self.assertEqual(effect_color(cfg, 0.5, 0.5), (0, 0, 100))
        self.assertEqual(effect_color(cfg, 1, 0.5), (100, 0, 0))

    def test_pulse_dims_without_changing_the_selected_color(self):
        cfg = AppConfig(sync_effect="pulse", sync_color="#00c864")
        self.assertEqual(effect_color(cfg, 0, 1), (0, 200, 100))
        self.assertEqual(effect_color(cfg, 0.5, 1), (0, 20, 10))
        cfg.sync_effect = "solid"
        self.assertEqual(effect_color(cfg, 0.5, 1), (0, 200, 100))
