"""Creates small, made-up files of events."""

import io
import zipfile
from typing import Final

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont

_POSTER_SIZE = (1280, 720)

# Only the first box of an MP4 file, which names the format. There is nothing to play.
MADE_UP_TRAILER = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"


def create_presskit(title: str) -> bytes:
    """A ZIP file with a text file."""
    output: Final = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", f"{title}\n")
    return output.getvalue()


def create_captions(text: str) -> bytes:
    """A WebVTT file that shows the text for five seconds."""
    return f"WEBVTT\n\n00:00.000 --> 00:05.000\n{text}\n".encode()


def draw_poster(title: str) -> bytes:
    """A PNG with the title in the middle."""
    image: Final = Image.new("RGB", _POSTER_SIZE, "#1e3a8a")
    width, height = _POSTER_SIZE
    ImageDraw.Draw(image).text(
        (width / 2, height / 2),
        title,
        fill="white",
        font=ImageFont.load_default(64),
        anchor="mm",
    )
    output: Final = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
