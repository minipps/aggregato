"""Small copies of cached images, for lists that show many covers at once.

A poster can be several megabytes, and a page of them would load for minutes on a phone. The copies
are made when first asked for and live beside the originals, not among them: they can always be made
again, so exports and backups leave them out.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Final

from PIL import Image, ImageOps

_WIDTH: Final = 400
_HEIGHT: Final = 600
"""The box a copy fits in: a cover at the largest size a list shows, on a high-density screen."""

_MAX_PIXELS: Final = 50_000_000
"""Refuse to decode anything larger. A tiny file can claim to be an enormous picture."""

_FORMATS: Final = ("JPEG", "PNG", "WEBP", "GIF", "AVIF", "BMP")
"""The decoders that outside data may reach. Any other image is served as it is."""

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="aggregato-thumbnail")
"""Bounds memory and CPU when one page asks for dozens of new covers."""


async def thumbnail(data_dir: Path, bytes_hash: str, original: Path) -> Path | None:
    """Return a WebP copy of a verified cached image, making it when it does not exist yet.

    Returns ``None`` when the image cannot be decoded; the caller then has the original to serve.
    """
    folder = data_dir / "thumbnails" / f"{_WIDTH}x{_HEIGHT}"
    path = folder / bytes_hash[:2] / f"{bytes_hash}.webp"
    if path.is_file():
        return path
    made = await asyncio.get_running_loop().run_in_executor(_pool, _make, original, path)
    return path if made else None


def _make(original: Path, path: Path) -> bool:
    """Write the copy atomically, so that nobody is served half of one."""
    temporary_path: Path | None = None
    try:
        with Image.open(original, formats=_FORMATS) as image:
            if image.width * image.height > _MAX_PIXELS:
                return False
            # Colors from a palette cannot be blended, which is what shrinking does.
            picture = image.convert("RGBA") if image.mode in ("1", "P") else image
            # Shrinks in place, and lets the JPEG decoder skip the detail that would be lost.
            picture.thumbnail((_WIDTH, _HEIGHT))
            upright = ImageOps.exif_transpose(picture)
            copy = upright.convert("RGBA" if upright.has_transparency_data else "RGB")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary_path = Path(file.name)
            copy.save(file, "WEBP", quality=80)
        os.replace(temporary_path, path)
        temporary_path = None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        # What Pillow raises for a damaged file depends on its format.
        return False
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return True
