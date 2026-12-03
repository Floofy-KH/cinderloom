"""Fake image generation and vision critique provider for offline testing.

Deterministic placeholder provider used by stage 3a. Produces small PNG files
whose bytes are a pure function of the prompt and refs, and scores spec items
using a deterministic hash so the same image+spec always yields the same
checklist. No credentials, no network, no real vision model.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    length = struct.pack(">I", len(data))
    chunk = chunk_type + data
    crc = struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)
    return length + chunk + crc


def generate_image(
    prompt: str,
    refs: dict[str, Any],
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Render a deterministic placeholder PNG from a prompt.

    Returns image metadata (width, height, format, mode, prompt_hash,
    result_path). The image bytes are a pure function of the prompt and refs.
    If output_path is None, no file is written and result_path is empty.
    """
    digest = hashlib.sha256(prompt.encode("utf-8")).digest()
    ref_hash = hashlib.sha256(json.dumps(refs, sort_keys=True).encode("utf-8")).digest()
    combined = digest + ref_hash

    width = 64
    height = 64
    r = combined[0]
    g = combined[1]
    b = combined[2]

    scanlines = bytearray()
    for y in range(height):
        scanlines.append(0)  # filter byte: none
        for x in range(width):
            px_r = (r + x * 3 + y) % 256
            px_g = (g + y * 3 + x) % 256
            px_b = (b + (x + y) * 2) % 256
            scanlines.extend((px_r, px_g, px_b, 255))

    compressed = zlib.compress(bytes(scanlines))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(
            PNG_SIGNATURE
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", compressed)
            + _chunk(b"IEND", b"")
        )

    return {
        "width": width,
        "height": height,
        "format": "png",
        "mode": "RGBA",
        "prompt_hash": combined.hex(),
        "result_path": str(output_path) if output_path is not None else "",
    }


def critique_image(
    image_path: str | Path,
    spec_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically critique an image against a list of spec items.

    Each spec item receives a pass/fail verdict. The result is a pure function
    of the image bytes and the spec items, so the same inputs always produce
    the same checklist.
    """
    image_bytes = Path(image_path).read_bytes()
    image_hash = hashlib.sha256(image_bytes).hexdigest()

    checklist: list[dict[str, Any]] = []
    for item in spec_items:
        item_id = str(item.get("id", ""))
        description = str(item.get("description", ""))
        combined = f"{image_hash}:{item_id}:{description}".encode()
        item_hash = hashlib.sha256(combined).hexdigest()
        passed = (int(item_hash[:2], 16) % 3) != 0
        checklist.append(
            {
                "id": item_id,
                "description": description,
                "passed": passed,
            }
        )

    all_passed = all(entry["passed"] for entry in checklist)
    return {
        "image_hash": image_hash,
        "checklist": checklist,
        "all_passed": all_passed,
    }
