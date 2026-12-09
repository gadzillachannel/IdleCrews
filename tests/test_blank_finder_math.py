"""Cross-platform unit tests for BlankFinder spatial math & lock-screen rejection (no Win32 required)."""
from __future__ import annotations

import unittest

from idlecrews.blank_finder import (
    DEFAULT_HOST_EXES,
    DEFAULT_HOST_TITLES,
    _generate_dodge_candidates,
    find_best_dodge_spot_in_image,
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


class DodgeCandidateBoundsTests(unittest.TestCase):
    def test_dodge_candidates_keep_visible_canvas_strictly_inside_work_rect(self) -> None:
        cases = [
            # Square 1:1 visible canvas (716x716) on primary monitor in dual-monitor setup
            ((0, 0, 2560, 1392), 736, 759, 10, 33, 10),
            # Landscape visible canvas (668x540) on primary monitor
            ((0, 0, 2560, 1392), 688, 583, 10, 33, 10),
            # Secondary monitor with non-zero origin
            ((2560, 357, 4480, 1389), 736, 759, 10, 33, 10),
        ]
        for work_rect, win_w, win_h, sc, tc, bc in cases:
            wl, wt, wr, wb = work_rect
            cands = _generate_dodge_candidates(work_rect, win_w, win_h, sc, tc, bc)
            self.assertGreaterEqual(len(cands), 4)
            vis_lefts = []
            vis_rights = []
            vis_tops = []
            vis_bottoms = []
            for x, y in cands:
                vl = x + sc
                vr = x + win_w - sc
                vt = y + tc
                vb = y + win_h - bc
                self.assertGreaterEqual(vl, wl, msg=f"Left bleed for {work_rect} win={win_w}x{win_h}")
                self.assertLessEqual(vr, wr, msg=f"Right bleed onto adjacent monitor for {work_rect} win={win_w}x{win_h}")
                self.assertGreaterEqual(vt, wt, msg=f"Top bleed for {work_rect} win={win_w}x{win_h}")
                self.assertLessEqual(vb, wb, msg=f"Bottom bleed onto taskbar for {work_rect} win={win_w}x{win_h}")
                vis_lefts.append(vl)
                vis_rights.append(vr)
                vis_tops.append(vt)
                vis_bottoms.append(vb)
            self.assertEqual(min(vis_lefts), wl)
            self.assertEqual(max(vis_rights), wr)
            self.assertEqual(min(vis_tops), wt)
            self.assertEqual(max(vis_bottoms), wb)

    @unittest.skipIf(Image is None, "Pillow not installed")
    def test_dodge_prefers_clean_pocket_over_busy_code_even_when_recently_visited(self) -> None:
        # 2560x1392 dark IDE screen: dense noisy code EVERYWHERE except one clean pocket around x=1100..1950, y=50..850
        work = (0, 0, 2560, 1392)
        img = Image.new("L", (2560, 1392), color=24)
        draw = ImageDraw.Draw(img)
        for y in range(20, 1370, 14):
            for x in range(20, 2540, 22):
                if 1050 <= x <= 1980 and 20 <= y <= 860:
                    continue  # Clean off-corner pocket (requires fine 9x5 grid!)
                draw.rectangle([x, y, x + 12, y + 6], fill=215)

        # Currently at far left (0..736), mouse pokes from left; even if the clean pocket was recently visited,
        # clutter-first scoring MUST still land inside the spotless pocket instead of jumping onto dense noisy code!
        cur_rect = (-10, 200, 726, 959)
        spot = find_best_dodge_spot_in_image(
            gray_img=img,
            work_rect=work,
            cur_rect=cur_rect,
            mouse_pos=(350, 560),
            side_crop=10,
            top_crop=33,
            bot_crop=10,
            recent_spots=[(1150, 0)],
        )
        self.assertIsNotNone(spot)
        assert spot is not None
        self.assertLess(spot.clutter, 0.08, msg=f"Expected spotless pocket, got clutter={spot.clutter} at ({spot.wx},{spot.wy})")
        self.assertGreaterEqual(spot.wx + 10, 950)
        self.assertLessEqual(spot.wx + 726, 2100)


if __name__ == "__main__":
    unittest.main()
