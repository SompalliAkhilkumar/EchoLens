"""Read actual screen pixels. OCR coordinates are relative to the capture region."""

from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
from dataclasses import dataclass

from PIL import Image


@dataclass(frozen=True)
class Frame:
    key: bytes
    pixels: bytes

    @classmethod
    def make(cls, pixels):
        return cls(hashlib.blake2s(pixels, digest_size=16).digest(), pixels)


@dataclass(frozen=True)
class Word:
    label: str
    x: int
    y: int
    confidence: float


def unique(words, label):
    hits = [w for w in words if w.label == label]
    if len(hits) == 1 and hits[0].confidence >= 60:
        return hits[0]
    return None


def read_words(frame):
    image = Image.open(io.BytesIO(frame.pixels)).convert("L")
    image = image.resize((image.width * 2, image.height * 2), Image.Resampling.BILINEAR)
    # Remove lightly tinted button backgrounds, keeping dark lettering.
    image = image.point(lambda v: 255 if v > 165 else v)
    data = io.BytesIO()
    image.save(data, format="PPM")
    result = subprocess.run(
        [
            os.environ.get("TESSERACT_CMD", "tesseract"),
            "stdin",
            "stdout",
            "-l",
            "eng",
            "--psm",
            "11",
            "tsv",
        ],
        input=data.getvalue(),
        capture_output=True,
        timeout=4,
        check=True,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    words = []
    for row in result.stdout.decode("utf-8", "replace").splitlines()[1:]:
        parts = row.split("\t", 11)
        if len(parts) != 12 or parts[0] != "5":
            continue
        label = parts[-1].lower().strip()
        if not re.fullmatch("[a-z]+", label):
            continue
        x, y, w, h = map(int, parts[6:10])
        words.append(
            Word(
                label, round((x + w / 2) / 2), round((y + h / 2) / 2), float(parts[10])
            )
        )
    return tuple(words)
