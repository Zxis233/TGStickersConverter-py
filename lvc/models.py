from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


OutputFormat = Literal["gif", "webp", "apng", "mp4", "mkv", "avif", "webm", "pngs"]

SUPPORTED_INPUT_SUFFIXES = {".tgs", ".json", ".lottie"}
SUPPORTED_OUTPUT_FORMATS: tuple[str, ...] = (
    "gif",
    "webp",
    "apng",
    "mp4",
    "mkv",
    "avif",
    "webm",
    "pngs",
)


@dataclass(frozen=True)
class AnimationMetadata:
    source: Path
    input_format: str
    width: int
    height: int
    frame_rate: float
    in_point: float
    out_point: float
    name: str | None = None

    @property
    def duration_frames(self) -> float:
        return max(0.0, self.out_point - self.in_point)

    @property
    def duration_seconds(self) -> float:
        if self.frame_rate <= 0:
            return 0.0
        return self.duration_frames / self.frame_rate

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        return self.source.stem


@dataclass(frozen=True)
class ConvertOptions:
    output_format: OutputFormat
    fps: int = 60
    speed: float = 1.0
    quality: int = 100
    width: int | None = 512
    height: int | None = None
    scale: float | None = None
    overwrite: bool = False
    keep_temp: bool = False
    dotlottie_id: str | None = None


@dataclass(frozen=True)
class ConvertResult:
    source: Path
    output: Path
    temp_dir: Path | None
    metadata: AnimationMetadata
    frame_count: int
    output_width: int
    output_height: int
