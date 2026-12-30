"""Draws images for made-up data."""

import io
from typing import Final

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont

_LOGO_SIZE = (640, 240)
_LOGO_MARGIN = 24
_MAX_FONT_SIZE = 72


def draw_logo(name: str, color: str) -> bytes:
    """A PNG with the name in the given color on a transparent background."""
    image: Final = Image.new("RGBA", _LOGO_SIZE)
    draw: Final = ImageDraw.Draw(image)
    width, height = _LOGO_SIZE
    draw.rounded_rectangle((4, 4, width - 5, height - 5), radius=32, outline=color, width=8)
    unscaled_length: Final = draw.textlength(name, font=ImageFont.load_default(_MAX_FONT_SIZE))
    scale: Final = min(1.0, (width - 2 * _LOGO_MARGIN) / unscaled_length)
    font: Final = ImageFont.load_default(int(_MAX_FONT_SIZE * scale))
    draw.text((width / 2, height / 2), name, fill=color, font=font, anchor="mm")
    output: Final = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
