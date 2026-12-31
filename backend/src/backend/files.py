"""Storing uploaded files and converting images.

A stored file never changes. A new version is a new file with a new name, so clients can cache files forever. The names
are random, so nobody can guess the address of a file that is not public yet.
"""

import asyncio
import io
import itertools
import os
import re
import shutil
from collections.abc import Collection
from pathlib import Path
from typing import BinaryIO
from typing import Final
from typing import NamedTuple
from typing import final
from uuid import UUID
from uuid import uuid4

import sqlalchemy as sa
from PIL import Image
from PIL import ImageOps
from PIL import ImageSequence
from PIL import UnidentifiedImageError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.config import SETTINGS
from backend.models.responses import ImageV1
from backend.models.responses import ImageVariantV1
from backend.models.tables import ImageVariant
from backend.models.tables import StoredFile
from backend.models.tables import StoredImage

# The formats that images can be uploaded in, by the name of their decoder in Pillow.
_IMAGE_FORMATS = ("GIF", "JPEG", "PNG", "WEBP")

# The media types of these formats, by the name that Pillow gives the format.
_IMAGE_MEDIA_TYPES = {
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",  # A JPEG with further pictures, such as a depth map. Only the first one is used.
    "PNG": "image/png",
    "WEBP": "image/webp",
}

# The media types of other files, by extension. None of them can run scripts in the browser, as HTML or SVG could.
_OTHER_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".vtt": "text/vtt",
    ".zip": "application/zip",
}

_PUBLIC_MEDIA_TYPES = {**_OTHER_MEDIA_TYPES, ".webp": "image/webp"}

# The widths in pixels that images are converted to. Images are never enlarged.
_IMAGE_WIDTHS = (160, 320, 640, 1280, 1920)

# Protects against small files that would need a lot of memory.
_MAX_IMAGE_PIXELS = 50_000_000

_WEBP_QUALITY = 82

# A limit of the WebP format, in pixels.
_MAX_WEBP_HEIGHT = 16383

# A limit of the WebP format.
_MAX_WEBP_PLAY_COUNT = 65535

_PUBLIC_NAME_PATTERN = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?:-[1-9][0-9]*\.webp|\.(?:mp4|vtt|zip))",
)


@final
class UnsupportedFileError(Exception):
    """The file is not an image in a supported format, or its type is not permitted."""


@final
class PublicFile(NamedTuple):
    path: Path
    media_type: str


@final
class _ConvertedVariant(NamedTuple):
    width: int
    height: int
    data: bytes


@final
class _ConvertedImage(NamedTuple):
    media_type: str  # Of the original.
    width: int
    height: int
    variants: list[_ConvertedVariant]


def _public_directory() -> Path:
    return SETTINGS.files_directory / "public"


def _originals_directory() -> Path:
    # Originals of images can contain private metadata, such as the place where a photo was taken.
    return SETTINGS.files_directory / "originals"


def _write(path: Path, source: BinaryIO) -> int:
    """Writes the file so that it is either complete or doesn't exist, and returns its size in bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Final = path.with_name(f"{path.name}.{uuid4()}.tmp")
    try:
        with temporary.open("xb") as target:
            shutil.copyfileobj(source, target)
            size: Final = target.tell()
            target.flush()
            os.fsync(target.fileno())
        _ = temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return size


def _target_widths(original_width: int) -> list[int]:
    """The widths of the variants. The largest one has the original width, unless that is larger than all others."""
    smaller: Final = [width for width in _IMAGE_WIDTHS if width < original_width]
    return smaller if len(smaller) == len(_IMAGE_WIDTHS) else [*smaller, original_width]


def _icc_profile(image: Image.Image) -> bytes | None:
    """The color profile, or `None` if it doesn't describe RGB colors, which the converted image has."""
    profile: Final[bytes | None] = image.info.get("icc_profile")
    # The header of a profile names its color space at this position.
    return profile if profile is not None and profile[16:20] == b"RGB " else None


def _frame_count(image: Image.Image) -> int:
    return 1 if image.format == "MPO" else getattr(image, "n_frames", 1)


def _first_frame(image: Image.Image) -> int:
    """The index of the first frame to show. A PNG can start with a picture that is not part of its animation."""
    return 1 if getattr(image, "default_image", False) and _frame_count(image) > 1 else 0


def _play_count(image: Image.Image) -> int:
    """How many times an animation is played in total, as WebP stores it. 0 means endlessly."""
    count: Final = int(image.info.get("loop", 1))
    # GIF stores how many times the animation is repeated after it was played once.
    is_repeat_count: Final = image.format == "GIF" and "loop" in image.info and count > 0
    return min(count + 1, _MAX_WEBP_PLAY_COUNT) if is_repeat_count else count


def _resized_frame(frame: Image.Image, size: tuple[int, int]) -> Image.Image:
    if frame.mode.startswith("I"):
        # Pillow cuts off values with 16 bits instead of scaling them to 8 bits.
        frame = frame.convert("I").point(lambda value: value * (1 / 256)).convert("L")  # type: ignore[reportUnknownMemberType]
    # Pictures without transparency get no alpha channel, which would make them larger.
    mode: Final = "RGBA" if frame.has_transparency_data else "RGB"
    converted: Final = ImageOps.exif_transpose(frame).convert(mode)
    return converted.resize(size, Image.Resampling.LANCZOS)  # type: ignore[reportUnknownMemberType]


def _variant(image: Image.Image, original_size: tuple[int, int], width: int) -> _ConvertedVariant:
    height: Final = max(1, round(original_size[1] * width / original_size[0]))
    frames: Final[list[Image.Image]] = []
    durations: Final[list[int]] = []
    for frame in itertools.islice(ImageSequence.Iterator(image), _first_frame(image), _frame_count(image)):
        frames.append(_resized_frame(frame, (width, height)))
        durations.append(int(frame.info.get("duration", 0)))
    # The metadata of the original, such as EXIF, is not copied. Only the color profile is, to keep the colors right.
    options: Final[dict[str, object]] = {"quality": _WEBP_QUALITY, "icc_profile": _icc_profile(image)}
    if len(frames) > 1:
        options.update(
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=_play_count(image),
        )
    output: Final = io.BytesIO()
    frames[0].save(output, "WEBP", **options)
    return _ConvertedVariant(width=width, height=height, data=output.getvalue())


def _convert_image(data: bytes) -> _ConvertedImage:
    try:
        with Image.open(io.BytesIO(data), formats=_IMAGE_FORMATS) as image:
            if image.width * image.height * _frame_count(image) > _MAX_IMAGE_PIXELS:
                raise UnsupportedFileError("The image has too many pixels.")
            if image.format is None:
                raise UnsupportedFileError("The format of the image is unknown.")
            media_type: Final = _IMAGE_MEDIA_TYPES[image.format]
            # Cameras store how the photo has to be rotated, so width and height may be swapped.
            original_size: Final = ImageOps.exif_transpose(image).size
            widths: Final = _target_widths(original_size[0])
            if original_size[1] * widths[-1] / original_size[0] > _MAX_WEBP_HEIGHT:
                raise UnsupportedFileError("The image is too tall for its width.")
            return _ConvertedImage(
                media_type=media_type,
                width=original_size[0],
                height=original_size[1],
                variants=[_variant(image, original_size, width) for width in widths],
            )
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as error:
        raise UnsupportedFileError("The file is not a readable JPEG, PNG, GIF or WebP image.") from error


def _variant_name(file_id: UUID, width: int) -> str:
    return f"{file_id}-{width}.webp"


async def store_image(session: AsyncSession, data: bytes, *, name: str, uploaded_by: int | None) -> UUID:
    """Stores an image and its smaller WebP versions, and returns its ID. Animations are kept.

    If the transaction of the session is rolled back, the written files stay on the disk without being used.

    @param name: The name of the file on the computer of the user.
    @param uploaded_by: The user who uploaded the file, or `None` for an automatic process.
    @raises UnsupportedFileError: If the data is not a readable JPEG, PNG, GIF or WebP image.
    """
    converted: Final = await asyncio.to_thread(_convert_image, data)
    file_id: Final = uuid4()

    def write_files() -> None:
        _ = _write(_originals_directory() / str(file_id), io.BytesIO(data))
        for variant in converted.variants:
            _ = _write(_public_directory() / _variant_name(file_id, variant.width), io.BytesIO(variant.data))

    await asyncio.to_thread(write_files)
    session.add(
        StoredFile(
            id=file_id,
            name=name,
            media_type=converted.media_type,
            size=len(data),
            uploaded_by=uploaded_by,
        ),
    )
    await session.flush()
    session.add(StoredImage(file_id=file_id, width=converted.width, height=converted.height))
    await session.flush()
    session.add_all(
        ImageVariant(file_id=file_id, width=variant.width, height=variant.height, size=len(variant.data))
        for variant in converted.variants
    )
    await session.flush()
    return file_id


async def store_file(session: AsyncSession, source: BinaryIO, *, name: str, uploaded_by: int | None) -> UUID:
    """Stores a file without changing it, such as a trailer or a press kit, and returns its ID.

    If the transaction of the session is rolled back, the written file stays on the disk without being used.

    @param name: The name of the file on the computer of the user. Its extension decides the media type.
    @param uploaded_by: The user who uploaded the file, or `None` for an automatic process.
    @raises UnsupportedFileError: If the extension is not permitted. Images are stored with `store_image`.
    """
    extension: Final = Path(name).suffix.lower()
    media_type: Final = _OTHER_MEDIA_TYPES.get(extension)
    if media_type is None:
        message: Final = f"Files with the extension `{extension}` are not permitted."
        raise UnsupportedFileError(message)
    file_id: Final = uuid4()
    size: Final = await asyncio.to_thread(_write, _public_directory() / f"{file_id}{extension}", source)
    session.add(StoredFile(id=file_id, name=name, media_type=media_type, size=size, uploaded_by=uploaded_by))
    await session.flush()
    return file_id


def _file_url(public_name: str) -> str:
    return f"{SETTINGS.backend_root_uri.rstrip('/')}/v1/files/{public_name}"


async def fetch_file_url(session: AsyncSession, file_id: UUID) -> str:
    """The address of a file that was stored with `store_file`."""
    file: Final = await session.get_one(StoredFile, file_id)
    return _file_url(f"{file_id}{Path(file.name).suffix.lower()}")


async def fetch_images(session: AsyncSession, file_ids: Collection[UUID]) -> dict[UUID, ImageV1]:
    """The addresses and sizes of images, by the ID of the image."""
    variants: Final = await session.scalars(
        sa
        .select(ImageVariant)
        .where(col(ImageVariant.file_id).in_(file_ids))
        .order_by(col(ImageVariant.file_id), col(ImageVariant.width)),
    )
    images: Final[dict[UUID, ImageV1]] = {}
    for variant in variants:
        images.setdefault(variant.file_id, ImageV1(variants=[])).variants.append(
            ImageVariantV1(
                url=_file_url(_variant_name(variant.file_id, variant.width)),
                width=variant.width,
                height=variant.height,
            ),
        )
    return images


def find_public_file(public_name: str) -> PublicFile | None:
    """The file with this name in its address, or `None` if there is none. Originals of images are never found."""
    # The pattern allows no path separators, so the path can't leave the directory.
    if _PUBLIC_NAME_PATTERN.fullmatch(public_name) is None:
        return None
    path: Final = _public_directory() / public_name
    return PublicFile(path, _PUBLIC_MEDIA_TYPES[path.suffix]) if path.is_file() else None
