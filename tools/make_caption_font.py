"""Regenerate the checked-in caption bitmap with Pillow 13.0.0.

Input: https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf
See main/fonts/OFL.txt. The target reads fixed-size glyphs straight from flash.
"""

from hashlib import sha256
from pathlib import Path
import sys


SOURCE = "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"
OUTPUT = Path(__file__).resolve().parents[1] / "main/fonts/caption.2bpp"
RANGES = [(0x4E00, 0x9FEF), (0x3000, 0x301F), (0xFF01, 0xFF5E)]
EXTRA = "·—‘’“”…℃"


def render(source):
    from PIL import Image, ImageDraw, ImageFont

    if sha256(source.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("Expected the pinned Noto Sans SC variable font")
    font = ImageFont.truetype(source, 18, layout_engine=ImageFont.Layout.BASIC)
    font.set_variation_by_axes([500])
    chars = "".join(chr(n) for lo, hi in RANGES for n in range(lo, hi + 1)) + EXTRA
    image = Image.new("L", (18, 20))
    draw = ImageDraw.Draw(image)
    result = bytearray()
    for char in chars:
        image.paste(0, (0, 0, 18, 20))
        draw.text((9, 16), char, font=font, fill=255, anchor="ms")
        pixels = image.tobytes()
        if not char.isspace() and not any(pixels):
            raise ValueError(f"Blank glyph U+{ord(char):04X}")
        for i in range(0, len(pixels), 4):
            a, b, c, d = pixels[i : i + 4]
            result.append((a & 192) | ((b >> 2) & 48) | ((c >> 4) & 12) | (d >> 6))
    return result


if __name__ == "__main__":
    OUTPUT.write_bytes(render(Path(sys.argv[1])))
