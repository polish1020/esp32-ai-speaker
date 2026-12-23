from pathlib import Path
import unittest

from tools.make_caption_font import EXTRA, OUTPUT, RANGES


class CaptionFontTests(unittest.TestCase):
    def test_bitmap_layout_and_labels(self):
        font = OUTPUT.read_bytes()
        alphabet = "".join(chr(n) for lo, hi in RANGES for n in range(lo, hi + 1)) + EXTRA
        stride = 18 * 20 // 4
        self.assertEqual(len(font), len(alphabet) * stride)
        for i, char in enumerate(alphabet):
            if not char.isspace():
                self.assertTrue(any(font[i * stride : (i + 1) * stride]), char)
        for name in ("main.c", "duplex.c", "dial.c", "local.c", "local_asr.c"):
            text = (Path(__file__).parents[1] / "main" / name).read_text()
            self.assertFalse(set(text) - set(alphabet) - set(map(chr, range(128))))
