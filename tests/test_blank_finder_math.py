"""Cross-platform unit tests for BlankFinder spatial math & lock-screen rejection (no Win32 required)."""
from __future__ import annotations

import unittest

from idlecrews.blank_finder import (
    DEFAULT_HOST_EXES,
    DEFAULT_HOST_TITLES,
    find_blank_autofit_in_image,
    find_blank_in_image,
)

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore


@unittest.skipIf(Image is None, "Pillow not installed")
class BlankFinderMathTests(unittest.TestCase):
    def test_finds_clean_right_half_blank_pocket(self) -> None:
        # 1280x720 dark IDE screenshot: left half dense noisy code, right half calm uniform dark panel
        img = Image.new("L", (1280, 720), color=24)
        draw = ImageDraw.Draw(img)
        for y in range(60, 680, 12):
            for x in range(40, 560, 18):
                draw.rectangle([x, y, x + 10, y + 5], fill=210)
        spot = find_blank_in_image(img, origin_x=0, origin_y=0, overlay_w=460, overlay_h=340)
        self.assertIsNotNone(spot)
        assert spot is not None
        self.assertGreaterEqual(spot.x, 540)
        self.assertLess(spot.std_dev, 8.0)

    def test_rejects_pure_black_lock_screen(self) -> None:
        img = Image.new("L", (1280, 720), color=0)
        spot = find_blank_in_image(img, origin_x=0, origin_y=0, overlay_w=460, overlay_h=340)
        self.assertIsNone(spot)

    def test_autofit_returns_valid_bounds(self) -> None:
        img = Image.new("L", (1280, 720), color=30)
        draw = ImageDraw.Draw(img)
        for y in range(60, 660, 14):
            draw.line([(40, y), (480, y)], fill=200, width=2)
        spot = find_blank_autofit_in_image(img, origin_x=0, origin_y=0)
        self.assertIsNotNone(spot)
        assert spot is not None
        self.assertGreaterEqual(spot.width, 320)
        self.assertGreaterEqual(spot.height, 260)

    def test_expanded_ai_host_exes_and_titles(self) -> None:
        for exe in ("mintty.exe", "wezterm-gui.exe", "alacritty.exe", "pwsh.exe", "zed.exe"):
            self.assertIn(exe, DEFAULT_HOST_EXES)
        for title in ("Stable Diffusion", "Forge", "ComfyUI", "LM Studio", "llama.cpp", "AnythingLLM"):
            self.assertIn(title, DEFAULT_HOST_TITLES)

    def test_sample_perimeter_luma_never_raises_name_error(self) -> None:
        from unittest import mock
        from idlecrews import blank_finder as bf_mod

        fake_grab = Image.new("RGB", (260, 260), color=(40, 40, 40))
        # Mock ImageGrab so unit tests NEVER depend on or capture the host desktop!
        with mock.patch.object(bf_mod.ImageGrab, "grab", return_value=fake_grab):
            res = bf_mod.sample_perimeter_luma((100, 100, 300, 300))
        self.assertTrue(res is None or (isinstance(res, float) and 0.0 <= res <= 255.0))


if __name__ == "__main__":
    unittest.main()
