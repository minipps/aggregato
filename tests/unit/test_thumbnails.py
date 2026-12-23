"""Small copies are made from untrusted files, so a bad one must only ever cost the copy."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from aggregato.images import thumbnails
from aggregato.images.thumbnails import thumbnail

HASH = "ab" + "0" * 62


def _original(tmp_path: Path, image: Image.Image, kind: str, **options: Any) -> Path:
    path = tmp_path / "images" / "original"
    path.parent.mkdir(exist_ok=True)
    image.save(path, kind, **options)
    return path


def _opened(path: Path | None) -> Image.Image:
    assert path is not None
    image = Image.open(io.BytesIO(path.read_bytes()))
    assert image.format == "WEBP"
    return image


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((1000, 1500), (400, 600)),
        ((3000, 3000), (400, 400)),
        # A picture that is already small keeps its size.
        ((90, 120), (90, 120)),
    ],
)
async def test_a_copy_fits_the_box_and_keeps_its_shape(
    tmp_path: Path, size: tuple[int, int], expected: tuple[int, int]
) -> None:
    original = _original(tmp_path, Image.new("RGB", size, "red"), "JPEG")
    before = original.read_bytes()

    copy = await thumbnail(tmp_path, HASH, original)

    assert _opened(copy).size == expected
    assert original.read_bytes() == before


async def test_a_copy_is_made_once(tmp_path: Path) -> None:
    original = _original(tmp_path, Image.new("RGB", (900, 900)), "PNG")
    first = await thumbnail(tmp_path, HASH, original)
    original.unlink()
    assert await thumbnail(tmp_path, HASH, original) == first


async def test_transparency_survives(tmp_path: Path) -> None:
    transparent = Image.new("P", (800, 800))
    transparent.info["transparency"] = 0
    original = _original(tmp_path, transparent, "PNG", transparency=0)
    copy = _opened(await thumbnail(tmp_path, HASH, original))
    assert copy.convert("RGBA").getpixel((10, 10))[3] == 0


async def test_a_photo_taken_sideways_is_turned_upright(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6
    original = _original(tmp_path, Image.new("RGB", (200, 100)), "JPEG", exif=exif)
    assert _opened(await thumbnail(tmp_path, HASH, original)).size == (100, 200)


async def test_a_file_that_cannot_be_decoded_leaves_nothing_behind(tmp_path: Path) -> None:
    original = _original(tmp_path, Image.effect_noise((900, 900), 50), "PNG")
    original.write_bytes(original.read_bytes()[:5_000])
    assert await thumbnail(tmp_path, HASH, original) is None
    assert [path for path in (tmp_path / "thumbnails").rglob("*") if path.is_file()] == []


async def test_a_format_outside_the_list_is_not_decoded(tmp_path: Path) -> None:
    original = _original(tmp_path, Image.new("RGB", (900, 900)), "TIFF")
    assert await thumbnail(tmp_path, HASH, original) is None


async def test_an_enormous_picture_is_not_decoded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(thumbnails, "_MAX_PIXELS", 899 * 900)
    original = _original(tmp_path, Image.new("1", (900, 900)), "PNG")
    assert await thumbnail(tmp_path, HASH, original) is None
