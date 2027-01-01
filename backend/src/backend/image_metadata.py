"""Removing metadata from images without decoding them, so the pictures stay exactly the same.

Each supported format consists of blocks with a type. Only the blocks that are needed to show the image correctly are
kept. This includes the color profile. Everything else is left out: EXIF, XMP, comments, texts, previews, and data after
the end of the image, such as the video of a "live photo".
"""

import struct
import zlib
from typing import Final
from typing import NamedTuple
from typing import final

from PIL import Image
from PIL.ExifTags import Base

# The signatures at the start of the formats.
_JPEG_SIGNATURE = b"\xff\xd8"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
_RIFF_HEADER_SIZE = 12

# The values of the EXIF tag for the rotation. 1 means that the image is stored upright.
_ROTATIONS = range(2, 9)

_EXIF_PREFIX = b"Exif\x00\x00"

# The size of the content that the segment of Adobe is defined to have.
_ADOBE_SEGMENT_SIZE = 12

# Chunks of a PNG with pixels, transparency, colors, the size of a pixel, and the frames of animations.
_PNG_CHUNKS = frozenset(
    {
        b"IHDR",
        b"PLTE",
        b"IDAT",
        b"IEND",
        b"tRNS",
        b"cHRM",
        b"gAMA",
        b"iCCP",
        b"sBIT",
        b"sRGB",
        b"cICP",
        b"mDCV",
        b"cLLI",
        b"bKGD",
        b"pHYs",
        b"acTL",
        b"fcTL",
        b"fdAT",
    },
)

# Chunks of a WebP with pixels, transparency, the color profile and the frames of animations.
_WEBP_CHUNKS = frozenset({b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"})
_WEBP_EXIF_FLAG = 0x08
_WEBP_XMP_FLAG = 0x04
_WEBP_FRAME_HEADER_SIZE = 16

# Extensions of a GIF that store how often its animation is repeated.
_GIF_LOOP_EXTENSIONS = (b"NETSCAPE2.0", b"ANIMEXTS1.0")


@final
class _JpegMarker:
    """The second byte of the markers that start the segments of a JPEG."""

    TEM = 0x01
    RESTART = range(0xD0, 0xD8)
    END_OF_IMAGE = 0xD9
    START_OF_SCAN = 0xDA
    APP0 = 0xE0  # The size of a pixel, and a preview.
    APP1 = 0xE1  # EXIF and XMP.
    APP2 = 0xE2  # The color profile, among others.
    APP14 = 0xEE  # How the colors are stored, if Adobe wrote the file.
    APPLICATION_DATA = range(0xE0, 0xF0)
    COMMENT = 0xFE


@final
class MalformedImageError(Exception):
    """The blocks of an image don't follow its format."""


@final
class FrameSizes(NamedTuple):
    """The size in pixels of an area that contains every frame of an image, and the number of the frames."""

    width: int
    height: int
    frames: int


def read_rotation(image: Image.Image) -> int | None:
    """The value of the EXIF tag for the rotation, or `None` if the image is stored upright. Metadata that can't be read
    is ignored.
    """
    try:
        rotation: Final[object] = image.getexif().get(Base.Orientation)
    except Exception:  # Pillow raises many kinds of errors here, and none of them affect the picture.
        return None
    return rotation if isinstance(rotation, int) and rotation in _ROTATIONS else None


def remove_metadata(data: bytes, rotation: int | None) -> bytes:
    """Returns the same image without metadata.

    @param data: A JPEG, PNG, GIF or WebP image.
    @param rotation: The value of the EXIF tag for the rotation, which the result contains. GIFs have none.
    @raises MalformedImageError: If the blocks of the image don't follow its format.
    """
    try:
        if data.startswith(_JPEG_SIGNATURE):
            return _clean_jpeg(data, rotation)
        if data.startswith(_PNG_SIGNATURE):
            return _clean_png(data, rotation)
        if data.startswith(_GIF_SIGNATURES):
            return _clean_gif(data)
        if data.startswith(b"RIFF") and data[8:_RIFF_HEADER_SIZE] == b"WEBP":
            return _clean_webp(data, rotation)
    except (IndexError, struct.error) as error:
        raise MalformedImageError("The image ends in the middle of a block.") from error
    raise MalformedImageError("The format of the image is unknown.")


def _rotation_exif(rotation: int) -> bytes:
    """EXIF data that contains nothing but the rotation."""
    exif: Final = Image.Exif()
    exif[Base.Orientation] = rotation
    return exif.tobytes().removeprefix(_EXIF_PREFIX)


def _take(data: bytes, start: int, size: int) -> bytes:
    """`size` bytes from the position `start`. Raises `MalformedImageError` if there are not enough."""
    if start + size > len(data):
        raise MalformedImageError("The image ends in the middle of a block.")
    return data[start : start + size]


def _clean_jpeg(data: bytes, rotation: int | None) -> bytes:
    output: Final = bytearray(_JPEG_SIGNATURE)
    if rotation is not None:
        output.extend(_jpeg_segment(_JpegMarker.APP1, _EXIF_PREFIX + _rotation_exif(rotation)))
    position = len(_JPEG_SIGNATURE)
    while True:
        # Decoders ignore other bytes between two segments.
        position = data.find(b"\xff", position)
        if position == -1:
            raise MalformedImageError("The JPEG has no end.")
        marker = data[position + 1]
        if marker == 0xFF:  # Padding in front of a marker.
            position += 1
            continue
        position += 2
        if marker == _JpegMarker.END_OF_IMAGE:
            output.extend(bytes((0xFF, marker)))
            return bytes(output)
        if marker in {0x00, _JpegMarker.TEM} or marker in _JpegMarker.RESTART:
            continue
        (size,) = struct.unpack_from(">H", data, position)
        content = _take(data, position, size)[2:]
        position += size
        cleaned = _clean_jpeg_segment(marker, content)
        if cleaned is not None:
            output.extend(_jpeg_segment(marker, cleaned))
        if marker == _JpegMarker.START_OF_SCAN:
            end = _end_of_scan(data, position)
            output.extend(data[position:end])
            position = end
            if end == len(data):
                # Some programs leave out the end, which decoders accept.
                output.extend(bytes((0xFF, _JpegMarker.END_OF_IMAGE)))
                return bytes(output)


def _jpeg_segment(marker: int, content: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(content) + 2) + content


def _clean_jpeg_segment(marker: int, content: bytes) -> bytes | None:
    """The content of the segment without metadata, or `None` if the whole segment is metadata."""
    if marker == _JpegMarker.COMMENT:
        return None
    if marker not in _JpegMarker.APPLICATION_DATA:
        return content
    if marker == _JpegMarker.APP0 and content.startswith(b"JFIF\x00"):
        # The last two of these bytes are the size of the preview that can follow.
        return content[:12] + b"\x00\x00"
    if marker == _JpegMarker.APP14 and content.startswith(b"Adobe"):
        return content[:_ADOBE_SEGMENT_SIZE]
    is_color_profile: Final = marker == _JpegMarker.APP2 and content.startswith(b"ICC_PROFILE\x00")
    return content if is_color_profile else None


def _end_of_scan(data: bytes, start: int) -> int:
    """The position of the next marker after the compressed pixels, or the end of the data."""
    position = start
    while (position := data.find(b"\xff", position)) != -1 and position + 1 < len(data):
        if data[position + 1] == 0xFF:  # Padding in front of a marker.
            position += 1
            continue
        # In compressed pixels, 0xFF is followed by 0x00. Restart markers are part of them, too.
        if data[position + 1] != 0x00 and data[position + 1] not in _JpegMarker.RESTART:
            return position
        position += 2
    return len(data)


def _clean_png(data: bytes, rotation: int | None) -> bytes:
    output: Final = bytearray(_PNG_SIGNATURE)
    position = len(_PNG_SIGNATURE)
    while True:
        (size,) = struct.unpack_from(">I", data, position)
        name = _take(data, position + 4, 4)
        # The size, the name and the checksum have four bytes each.
        chunk = _take(data, position, size + 12)
        position += len(chunk)
        if name in _PNG_CHUNKS:
            output.extend(chunk)
        if name == b"IHDR" and rotation is not None:
            exif = b"eXIf" + _rotation_exif(rotation)
            output.extend(struct.pack(">I", len(exif) - 4) + exif + struct.pack(">I", zlib.crc32(exif)))
        if name == b"IEND":
            return bytes(output)


def _gif_color_table_size(flags: int) -> int:
    return 3 << ((flags & 0x07) + 1) if flags & 0x80 else 0


def _end_of_gif_sub_blocks(data: bytes, start: int) -> int:
    """The position after the blocks of up to 255 bytes that end with an empty one."""
    position = start
    while (size := data[position]) != 0:
        position += size + 1
    return position + 1


def _clean_gif_extension(extension: bytes) -> bytes:
    """The extension without metadata, which is empty if all of it is metadata. Only blocks of the defined size are
    kept, because others could follow them.
    """
    # The duration and the transparency of the next frame.
    if extension.startswith(b"\x21\xf9\x04"):
        return extension[:7] + b"\x00"
    # How often the animation is repeated.
    is_loop: Final = extension.startswith(b"\x21\xff\x0b") and extension[3:14] in _GIF_LOOP_EXTENSIONS
    if is_loop and extension[14:16] == b"\x03\x01":
        return extension[:18] + b"\x00"
    return b""


def _clean_gif(data: bytes) -> bytes:
    header_size: Final = 13 + _gif_color_table_size(data[10])
    output: Final = bytearray(_take(data, 0, header_size))
    position = header_size
    # Some programs leave out the last block, which decoders accept.
    while position < len(data):
        start = position
        match data[position]:
            case 0x21:  # An extension.
                position = _end_of_gif_sub_blocks(data, position + 2)
                output.extend(_clean_gif_extension(data[start:position]))
            case 0x2C:  # A frame.
                position += 10 + _gif_color_table_size(data[position + 9])
                # One byte describes the compression.
                position = _end_of_gif_sub_blocks(data, position + 1)
                output.extend(data[start:position])
            case 0x3B:  # The end.
                break
            case _:
                position += 1  # Decoders ignore other bytes between two blocks.
    return bytes(output + b"\x3b")


def read_gif_size(data: bytes) -> FrameSizes:
    """The sizes of the frames of a GIF, which can be larger than its header says.

    @param data: A GIF, as `remove_metadata` returns it.
    """
    width, height, flags = struct.unpack_from("<HHB", data, 6)
    frames = 0
    position = 13 + _gif_color_table_size(flags)
    while data[position] != 0x3B:
        if data[position] == 0x21:
            position = _end_of_gif_sub_blocks(data, position + 2)
            continue
        left, top, frame_width, frame_height, flags = struct.unpack_from("<HHHHB", data, position + 1)
        width = max(width, left + frame_width)
        height = max(height, top + frame_height)
        frames += 1
        position = _end_of_gif_sub_blocks(data, position + 11 + _gif_color_table_size(flags))
    return FrameSizes(width, height, frames)


def _clean_webp(data: bytes, rotation: int | None) -> bytes:
    (size,) = struct.unpack_from("<I", data, 4)
    chunks: Final = bytearray(_clean_webp_chunks(_take(data, 0, size + 8)[_RIFF_HEADER_SIZE:], rotation))
    if rotation is not None:
        chunks.extend(_webp_chunk(b"EXIF", _rotation_exif(rotation)))
    return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WEBP" + bytes(chunks)


def _webp_chunk(name: bytes, content: bytes) -> bytes:
    # A chunk always has an even number of bytes.
    return name + struct.pack("<I", len(content)) + content + b"\x00" * (len(content) % 2)


def _clean_webp_chunks(chunks: bytes, rotation: int | None) -> bytes:
    output: Final = bytearray()
    position = 0
    while position < len(chunks):
        name = _take(chunks, position, 4)
        (size,) = struct.unpack_from("<I", chunks, position + 4)
        content = _take(chunks, position + 8, size)
        position += 8 + size + size % 2
        if name == b"VP8X":
            flags = content[0] & ~(_WEBP_EXIF_FLAG | _WEBP_XMP_FLAG)
            content = bytes((flags | (_WEBP_EXIF_FLAG if rotation is not None else 0),)) + content[1:]
        elif name == b"ANMF":
            frame_header = _take(content, 0, _WEBP_FRAME_HEADER_SIZE)
            content = frame_header + _clean_webp_chunks(content[_WEBP_FRAME_HEADER_SIZE:], None)
        if name in _WEBP_CHUNKS:
            output.extend(_webp_chunk(name, content))
    return bytes(output)
