"""Tests storing and serving files with a real PostgreSQL database and the file system."""

import io
import struct
from pathlib import Path
from typing import Final
from typing import Literal
from unittest.mock import AsyncMock
from unittest.mock import Mock
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx2 import Response
from PIL import Image
from PIL import ImageCms
from PIL.PngImagePlugin import PngInfo
from sqlalchemy.exc import DatabaseError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.config import SETTINGS
from backend.files import UnsupportedFileError
from backend.files import fetch_file_url
from backend.files import fetch_images
from backend.files import store_file
from backend.files import store_image
from backend.main import app
from backend.models.tables import StoredFile
from backend.models.tables import StoredImage
from backend.routes.v1 import files as files_route

from .people import add_user

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]


_EXIF_ORIENTATION = 0x0112
_EXIF_ARTIST = 0x013B
_EXIF_X_RESOLUTION = 0x011A
_ROTATED_BY_90_DEGREES = 6


@pytest.fixture(autouse=True)
def all_images_are_public(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the content of the images, not about who uses them."""
    monkeypatch.setattr(files_route, "is_public_image", AsyncMock(return_value=True))


def _image(size: tuple[int, int], image_format: str = "PNG", mode: str = "RGB", **options: object) -> bytes:
    output: Final = io.BytesIO()
    # The alpha channel only exists in the modes that support it.
    Image.new(mode, size, "#ff000080" if mode == "RGBA" else "red").save(output, image_format, **options)
    return output.getvalue()


def _animation(image_format: str) -> bytes:
    frames: Final = [Image.effect_noise((20, 20), 50) for _ in range(3)]
    output: Final = io.BytesIO()
    frames[0].save(output, image_format, save_all=True, append_images=frames[1:])
    return output.getvalue()


def _gif_with_large_frame() -> bytes:
    """A GIF with the size 1x1 in its header and a second frame of 8000x8000 pixels."""
    small: Final = _image((1, 1), "GIF")
    large: Final = _image((8000, 8000), "GIF")
    frame: Final = large[large.index(b"\x2c\x00\x00\x00\x00") :]
    # The last byte of the small image is the end of the file.
    return small[:-1] + frame


def _get(url: str, headers: dict[str, str] | None = None) -> Response:
    return TestClient(app).get(url.removeprefix(SETTINGS.backend_root_uri), headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("image_format", "media_type"),
    [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("GIF", "image/gif"), ("WEBP", "image/webp")],
)
async def test_images_are_converted_to_webp(db: AsyncSession, image_format: str, media_type: str) -> None:
    user_id: Final = await add_user(db)

    file_id: Final = await store_image(db, _image((400, 200), image_format), name="photo", uploaded_by=user_id)

    file: Final = await db.get_one(StoredFile, file_id)
    assert (file.name, file.media_type, file.uploaded_by) == ("photo", media_type, user_id)
    original: Final = await db.get_one(StoredImage, file_id)
    assert (original.width, original.height) == (400, 200)
    variants: Final = (await fetch_images(db, [file_id]))[file_id].variants
    assert [(variant.width, variant.height) for variant in variants] == [(160, 80), (320, 160), (400, 200)]
    for variant in variants:
        response = _get(variant.url)
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "image/webp"
        with Image.open(io.BytesIO(response.content)) as image:
            assert (image.format, image.size) == ("WEBP", (variant.width, variant.height))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("width", "expected"),
    [
        pytest.param(100, [100], id="small images are not enlarged"),
        pytest.param(160, [160], id="exactly the smallest size"),
        pytest.param(2000, [160, 320, 640, 1280, 1920], id="large images are reduced"),
    ],
)
async def test_sizes_depend_on_the_original(db: AsyncSession, width: int, expected: list[int]) -> None:
    file_id: Final = await store_image(db, _image((width, 50)), name="image.png", uploaded_by=None)

    variants: Final = (await fetch_images(db, [file_id]))[file_id].variants

    assert [variant.width for variant in variants] == expected


@pytest.mark.asyncio
async def test_photos_are_rotated_and_lose_their_metadata(db: AsyncSession) -> None:
    exif: Final = Image.Exif()
    exif[_EXIF_ORIENTATION] = _ROTATED_BY_90_DEGREES
    exif[_EXIF_ARTIST] = "Private name"

    file_id: Final = await store_image(
        db,
        _image((100, 50), "JPEG", exif=exif),
        name="photo.jpg",
        uploaded_by=None,
    )

    (variant,) = (await fetch_images(db, [file_id]))[file_id].variants
    assert (variant.width, variant.height) == (50, 100)
    content: Final = _get(variant.url).content
    assert b"Private name" not in content
    with Image.open(io.BytesIO(content)) as image:
        assert image.size == (50, 100)
        assert not image.getexif()


@pytest.mark.asyncio
async def test_transparency_and_animations_are_kept(db: AsyncSession) -> None:
    transparent_id: Final = await store_image(
        db,
        _image((20, 20), mode="RGBA"),
        name="logo.png",
        uploaded_by=None,
    )
    frames: Final = [Image.new("RGB", (20, 20), color) for color in ["red", "green", "blue"]]
    animation: Final = io.BytesIO()
    frames[0].save(animation, "GIF", save_all=True, append_images=frames[1:], duration=[100, 200, 300], loop=0)
    animated_id: Final = await store_image(db, animation.getvalue(), name="logo.gif", uploaded_by=None)

    images: Final = await fetch_images(db, [transparent_id, animated_id])

    with Image.open(io.BytesIO(_get(images[transparent_id].variants[0].url).content)) as image:
        assert image.mode == "RGBA"
    with Image.open(io.BytesIO(_get(images[animated_id].variants[0].url).content)) as image:
        assert getattr(image, "n_frames", 1) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("image_format", "options", "expected"),
    [
        pytest.param("GIF", {}, 1, id="GIF that is played once"),
        pytest.param("GIF", {"loop": 0}, 0, id="endless GIF"),
        pytest.param("GIF", {"loop": 1}, 2, id="GIF that is repeated once"),
        pytest.param("GIF", {"loop": 65535}, 65535, id="GIF with the largest number"),
        pytest.param("PNG", {"loop": 2}, 2, id="PNG that is played twice"),
    ],
)
async def test_animations_are_played_as_often_as_the_original(
    db: AsyncSession,
    image_format: str,
    options: dict[str, int],
    expected: int,
) -> None:
    first, second = (Image.new("RGB", (20, 20), color) for color in ["red", "blue"])
    animation: Final = io.BytesIO()
    first.save(animation, image_format, save_all=True, append_images=[second], duration=100, **options)

    file_id: Final = await store_image(db, animation.getvalue(), name="logo", uploaded_by=None)

    (variant,) = (await fetch_images(db, [file_id]))[file_id].variants
    with Image.open(io.BytesIO(_get(variant.url).content)) as image:
        assert image.info["loop"] == expected


@pytest.mark.asyncio
async def test_picture_outside_of_an_animation_is_left_out(db: AsyncSession) -> None:
    picture, *frames = (Image.new("RGB", (20, 20), color) for color in ["red", "lime", "blue"])
    animation: Final = io.BytesIO()
    picture.save(animation, "PNG", save_all=True, default_image=True, append_images=frames, duration=100)

    file_id: Final = await store_image(db, animation.getvalue(), name="logo.png", uploaded_by=None)

    (variant,) = (await fetch_images(db, [file_id]))[file_id].variants
    with Image.open(io.BytesIO(_get(variant.url).content)) as image:
        assert getattr(image, "n_frames", 1) == 2
        assert image.convert("RGB").getpixel((10, 10)) == pytest.approx((0, 255, 0), abs=10)


@pytest.mark.asyncio
async def test_only_the_first_picture_of_a_photo_is_used(db: AsyncSession) -> None:
    photo: Final = io.BytesIO()
    pictures: Final = [Image.new("RGB", (20, 20), color) for color in ["red", "blue"]]
    pictures[0].save(photo, "MPO", save_all=True, append_images=pictures[1:])

    file_id: Final = await store_image(db, photo.getvalue(), name="photo.jpg", uploaded_by=None)

    assert (await db.get_one(StoredFile, file_id)).media_type == "image/jpeg"
    (variant,) = (await fetch_images(db, [file_id]))[file_id].variants
    with Image.open(io.BytesIO(_get(variant.url).content)) as image:
        assert getattr(image, "n_frames", 1) == 1
        assert image.convert("RGB").getpixel((10, 10)) == pytest.approx((255, 0, 0), abs=10)


@pytest.mark.asyncio
async def test_grayscale_images_with_16_bits_keep_their_brightness(db: AsyncSession) -> None:
    output: Final = io.BytesIO()
    Image.new("I;16", (20, 20), 128 * 256).save(output, "PNG")

    file_id: Final = await store_image(db, output.getvalue(), name="logo.png", uploaded_by=None)

    (variant,) = (await fetch_images(db, [file_id]))[file_id].variants
    with Image.open(io.BytesIO(_get(variant.url).content)) as image:
        assert image.convert("L").getpixel((10, 10)) == pytest.approx(128, abs=3)


@pytest.mark.asyncio
async def test_colors_are_converted_from_the_profile_to_srgb(db: AsyncSession) -> None:
    lab: Final = _profile("LAB")
    swapped: Final = _swapped_srgb_profile()

    converted: Final = await _first_variant(db, _image((20, 20), icc_profile=swapped))
    unfitting: Final = await _first_variant(db, _image((20, 20), icc_profile=lab))
    broken: Final = await _first_variant(db, _image((20, 20), icc_profile=b"broken" * 30))

    # This profile says that the red values are green.
    assert converted.convert("RGB").getpixel((10, 10)) == pytest.approx((0, 255, 0), abs=10)
    # Profiles that can't be used are ignored.
    for image in [unfitting, broken]:
        assert image.convert("RGB").getpixel((10, 10)) == pytest.approx((255, 0, 0), abs=10)
    assert all("icc_profile" not in image.info for image in [converted, unfitting, broken])


def _profile(color_space: Literal["LAB", "sRGB"]) -> bytes:
    profile: Final = ImageCms.createProfile(color_space)  # type: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return ImageCms.ImageCmsProfile(profile).tobytes()  # type: ignore[reportUnknownArgumentType]


def _swapped_srgb_profile() -> bytes:
    """A profile for sRGB in which red and green are swapped."""
    profile: Final = bytearray(_profile("sRGB"))
    red, green = profile.index(b"rXYZ"), profile.index(b"gXYZ")
    # An entry in the list of tags consists of a name, a position and a size.
    profile[red : red + 4], profile[green : green + 4] = profile[green : green + 4], profile[red : red + 4]
    return bytes(profile)


async def _first_variant(db: AsyncSession, data: bytes) -> Image.Image:
    file_id: Final = await store_image(db, data, name="photo", uploaded_by=None)
    variants: Final = (await fetch_images(db, [file_id]))[file_id].variants
    return Image.open(io.BytesIO(_get(variants[0].url).content))


@pytest.mark.asyncio
async def test_photo_with_broken_metadata_is_accepted(db: AsyncSession) -> None:
    exif: Final = Image.Exif()
    exif[_EXIF_ORIENTATION] = _ROTATED_BY_90_DEGREES
    exif[_EXIF_ARTIST] = "not a number"
    # Pillow doesn't write a resolution that is a text, so the ID of a tag with a text is changed afterwards.
    broken_exif: Final = exif.tobytes().replace(struct.pack("<H", _EXIF_ARTIST), struct.pack("<H", _EXIF_X_RESOLUTION))

    image: Final = await _first_variant(db, _image((100, 50), "JPEG", exif=broken_exif))

    assert image.size == (50, 100)


@pytest.mark.asyncio
async def test_original_images_are_kept_but_never_served(db: AsyncSession, files_directory: Path) -> None:
    text: Final = PngInfo()
    text.add_text("Author", "Private name")

    file_id: Final = await store_image(
        db,
        _image((10, 10), pnginfo=text),
        name="photo.png",
        uploaded_by=None,
    )

    original: Final = (files_directory / "originals" / str(file_id)).read_bytes()
    assert original == _image((10, 10))
    assert (await db.get_one(StoredFile, file_id)).size == len(original)
    for name in [str(file_id), f"{file_id}.png", f"{file_id}.webp", f"..%2Foriginals%2F{file_id}"]:
        assert _get(f"/v1/files/{name}").status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"<svg xmlns='http://www.w3.org/2000/svg'/>", id="SVG"),
        pytest.param(_image((50, 50))[:60], id="incomplete"),
        pytest.param(_image((50, 50), "BMP"), id="unsupported format"),
        pytest.param(_image((10_000, 6_000), "PNG", "1"), id="too many pixels"),
        pytest.param(_image((10_000, 10_000), "PNG", "1"), id="so many pixels that Pillow warns"),
        pytest.param(_image((100, 17_000), "PNG", "1"), id="too tall for WebP"),
        pytest.param(_gif_with_large_frame(), id="GIF with a frame that is larger than the image"),
        pytest.param(_animation("GIF")[:-60], id="incomplete GIF"),
        pytest.param(_animation("PNG").replace(b"fdAT", b"fdAT\xff", 1), id="PNG with a damaged frame"),
    ],
)
async def test_unsupported_images_are_rejected(db: AsyncSession, files_directory: Path, data: bytes) -> None:
    with pytest.raises(UnsupportedFileError):
        _ = await store_image(db, data, name="image.png", uploaded_by=None)

    assert list(files_directory.iterdir()) == []


@pytest.mark.asyncio
async def test_pixels_are_counted_before_they_are_decoded(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    # Reading the rotation of a PNG decodes all of its pixels.
    read_rotation: Final = Mock()
    monkeypatch.setattr("backend.files.read_rotation", read_rotation)

    with pytest.raises(UnsupportedFileError):
        _ = await store_image(db, _image((10_000, 6_000), "PNG", "1"), name="image.png", uploaded_by=None)

    read_rotation.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "media_type"),
    [("Trailer.MP4", "video/mp4"), ("captions.vtt", "text/vtt"), ("press-kit.zip", "application/zip")],
)
async def test_other_files_are_stored_unchanged(db: AsyncSession, name: str, media_type: str) -> None:
    data: Final = b"0123456789"

    url: Final = await fetch_file_url(db, await store_file(db, io.BytesIO(data), name=name, uploaded_by=None))

    response: Final = _get(url)
    assert response.content == data
    assert response.headers["Content-Type"].split(";")[0] == media_type
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    # Browsers load only parts of a video, for example to jump to a later position.
    part: Final = _get(url, {"Range": "bytes=2-4"})
    assert (part.status_code, part.content) == (206, b"234")


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["page.html", "image.svg", "photo.png", "script.js", "no-extension", ".zip"])
async def test_files_with_other_extensions_are_rejected(db: AsyncSession, files_directory: Path, name: str) -> None:
    with pytest.raises(UnsupportedFileError):
        _ = await store_file(db, io.BytesIO(b"data"), name=name, uploaded_by=None)

    assert list(files_directory.iterdir()) == []


@pytest.mark.parametrize("name", [f"{uuid4()}.mp4", f"{uuid4()}-160.webp", "..%2F..%2Fetc%2Fpasswd", "a.zip"])
def test_unknown_files_are_not_found(name: str) -> None:
    assert _get(f"/v1/files/{name}").status_code == 404


@pytest.mark.asyncio
async def test_files_cannot_be_changed_in_the_database(db: AsyncSession) -> None:
    file_id: Final = await store_file(db, io.BytesIO(b"data"), name="a.zip", uploaded_by=None)

    with pytest.raises(DatabaseError, match="append-only"):
        _ = await db.execute(sa.update(StoredFile).where(col(StoredFile.id) == file_id).values(name="b.zip"))
