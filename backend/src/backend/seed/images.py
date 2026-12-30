"""Draws images for made-up data."""

import io
from typing import Final

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont

_LOGO_SIZE = (640, 240)
_LOGO_MARGIN = 24
_MAX_FONT_SIZE = 72


def draw_photo(name: str, color: str) -> bytes:
    """A square PNG with the initials of the name on a background in the given color."""
    size: Final = 800
    image: Final = Image.new("RGB", (size, size), color)
    initials: Final = "".join(part[0] for part in name.split()[:2]).upper()
    ImageDraw.Draw(image).text(
        (size / 2, size / 2),
        initials,
        fill="white",
        font=ImageFont.load_default(size // 2),
        anchor="mm",
    )
    return _png(image)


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
    return _png(image)


def _png(image: Image.Image) -> bytes:
    output: Final = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
