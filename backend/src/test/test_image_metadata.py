import io
from typing import Final

import pytest
from PIL import Image
from PIL import ImageCms
from PIL import ImageSequence
from PIL.ExifTags import Base
from PIL.PngImagePlugin import PngInfo

from backend.image_metadata import FrameSizes
from backend.image_metadata import MalformedImageError
from backend.image_metadata import read_gif_size
from backend.image_metadata import read_rotation
from backend.image_metadata import remove_metadata

_SECRET = b"Private name"
_ROTATED_BY_90_DEGREES = 6


def _picture(mode: str) -> Image.Image:
    noise: Final = Image.effect_noise((60, 40), 60)
    return Image.merge("RGB", [noise, noise.rotate(180), noise.transpose(Image.Transpose.FLIP_LEFT_RIGHT)]).convert(
        mode
    )


def _image_with_metadata(image_format: str, *, mode: str = "RGB", is_animated: bool = False) -> bytes:
    exif: Final = Image.Exif()
    exif[Base.Orientation] = _ROTATED_BY_90_DEGREES
    exif[Base.Artist] = _SECRET.decode()
    texts: Final = PngInfo()
    texts.add_text("Author", _SECRET.decode())
    texts.add_itxt("Comment", _SECRET.decode())
    options_by_format: Final[dict[str, dict[str, object]]] = {
        "JPEG": {"exif": exif, "xmp": _SECRET, "comment": _SECRET},
        "PNG": {"exif": exif, "pnginfo": texts},
        "GIF": {"comment": _SECRET},
        "WEBP": {"exif": exif, "xmp": _SECRET},
    }
    options: Final = options_by_format[image_format]
    if image_format != "GIF":
        profile: Final = ImageCms.createProfile("sRGB")  # type: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        options["icc_profile"] = ImageCms.ImageCmsProfile(profile).tobytes()  # type: ignore[reportUnknownArgumentType]
    if is_animated:
        options.update(save_all=True, append_images=[_picture(mode), _picture(mode)], duration=[50, 100, 150], loop=3)
    output: Final = io.BytesIO()
    _picture(mode).save(output, image_format, **options)
    return output.getvalue()


def _content(data: bytes) -> tuple[object, ...]:
    """The pixels and the durations of all frames, the number of repetitions, the color profile and the rotation."""
    with Image.open(io.BytesIO(data)) as image:
        rotation: Final = read_rotation(image)
        frames: Final = [
            (frame.convert("RGBA").tobytes(), frame.info.get("duration")) for frame in ImageSequence.Iterator(image)
        ]
        return frames, image.info.get("loop"), image.info.get("icc_profile"), rotation


@pytest.mark.parametrize(
    ("image_format", "mode", "is_animated"),
    [
        ("JPEG", "RGB", False),
        ("JPEG", "L", False),
        ("JPEG", "CMYK", False),
        ("PNG", "RGB", False),
        ("PNG", "RGBA", False),
        ("PNG", "P", False),
        ("PNG", "RGB", True),
        ("GIF", "RGB", False),
        ("GIF", "RGB", True),
        ("WEBP", "RGB", False),
        ("WEBP", "RGBA", False),
        ("WEBP", "RGB", True),
    ],
)
def test_only_metadata_is_removed(image_format: str, mode: str, is_animated: bool) -> None:
    data: Final = _image_with_metadata(image_format, mode=mode, is_animated=is_animated)
    assert _SECRET in data

    cleaned: Final = remove_metadata(data, None if image_format == "GIF" else _ROTATED_BY_90_DEGREES)

    assert _SECRET not in cleaned
    assert _content(cleaned) == _content(data)


def test_data_after_the_colors_of_a_jpeg_is_removed() -> None:
    data: Final = _image_with_metadata("JPEG", mode="CMYK")
    start: Final = data.index(b"\xff\xee\x00\x0eAdobe")
    end: Final = start + 16
    size: Final = (14 + len(_SECRET)).to_bytes(2)
    hidden: Final = data[: start + 2] + size + data[start + 4 : end] + _SECRET + data[end:]

    assert remove_metadata(hidden, None) == remove_metadata(data, None)


@pytest.mark.parametrize(
    "extension",
    [
        pytest.param(b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x03\x00", id="repetitions"),
        pytest.param(b"\x21\xf9\x04", id="duration"),
    ],
)
def test_data_after_the_extensions_of_a_gif_is_removed(extension: bytes) -> None:
    data: Final = _image_with_metadata("GIF", is_animated=True)
    start: Final = data.index(extension)
    end: Final = start + (len(extension) if extension.endswith(b"\x00") else len(extension) + 4)
    assert data[end] == 0
    hidden: Final = data[:end] + bytes((len(_SECRET),)) + _SECRET + data[end:]

    assert remove_metadata(hidden, None) == remove_metadata(data, None)


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "GIF", "WEBP"])
def test_data_after_the_image_is_removed(image_format: str) -> None:
    data: Final = _image_with_metadata(image_format)

    assert remove_metadata(data + _SECRET, None) == remove_metadata(data, None)


@pytest.mark.parametrize("image_format", ["JPEG", "PNG", "GIF", "WEBP"])
def test_incomplete_images_raise_only_one_kind_of_error(image_format: str) -> None:
    data: Final = _image_with_metadata(image_format, is_animated=image_format != "JPEG")

    for size in range(0, len(data), 7):
        try:
            cleaned = remove_metadata(data[:size], None)
        except MalformedImageError:
            continue
        # A missing end is accepted in the formats in which decoders accept it, too.
        assert image_format in {"JPEG", "GIF"}
        assert _SECRET not in cleaned


def test_unknown_formats_are_rejected() -> None:
    with pytest.raises(MalformedImageError):
        _ = remove_metadata(b"BM", None)


def test_gif_size_contains_every_frame() -> None:
    assert read_gif_size(remove_metadata(_image_with_metadata("GIF", is_animated=True), None)) == FrameSizes(60, 40, 3)
