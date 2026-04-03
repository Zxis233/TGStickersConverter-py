from __future__ import annotations

import io
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Sequence

from .models import (
    AnimationMetadata,
    ConvertOptions,
    ConvertResult,
    OutputFormat,
    SUPPORTED_INPUT_SUFFIXES,
)

ProgressCallback = Callable[[str], None]


class ConversionError(RuntimeError):
    pass


def noop_progress(_: str) -> None:
    return


def load_animation(source: Path, dotlottie_id: str | None = None):
    _, _, import_dotlottie, parse_tgs = _import_lottie_runtime()
    source = source.expanduser().resolve()
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_INPUT_SUFFIXES:
        raise ConversionError(f"Unsupported input format: {source.suffix}")

    if suffix == ".lottie":
        return import_dotlottie(str(source), id=dotlottie_id)

    return parse_tgs(str(source))


def probe_animation(source: Path, dotlottie_id: str | None = None) -> AnimationMetadata:
    source = source.expanduser().resolve()
    animation = load_animation(source, dotlottie_id=dotlottie_id)
    return metadata_from_animation(source, animation)


def metadata_from_animation(source: Path, animation) -> AnimationMetadata:
    return AnimationMetadata(
        source=source,
        input_format=source.suffix.lower().lstrip("."),
        width=int(round(animation.width)),
        height=int(round(animation.height)),
        frame_rate=float(animation.frame_rate),
        in_point=float(animation.in_point),
        out_point=float(animation.out_point),
        name=getattr(animation, "name", None),
    )


def metadata_to_dict(metadata: AnimationMetadata) -> dict[str, object]:
    return {
        "source": str(metadata.source),
        "input_format": metadata.input_format,
        "name": metadata.name,
        "width": metadata.width,
        "height": metadata.height,
        "frame_rate": metadata.frame_rate,
        "in_point": metadata.in_point,
        "out_point": metadata.out_point,
        "duration_frames": metadata.duration_frames,
        "duration_seconds": metadata.duration_seconds,
    }


def resolve_output_size(
    metadata: AnimationMetadata,
    width: int | None,
    height: int | None,
    scale: float | None,
) -> tuple[int, int]:
    if scale is not None:
        if scale <= 0:
            raise ConversionError("Scale must be greater than 0.")
        resolved_width = max(1, int(round(metadata.width * scale)))
        resolved_height = max(1, int(round(metadata.height * scale)))
        return resolved_width, resolved_height

    if width is not None and width <= 0:
        raise ConversionError("Width must be greater than 0.")
    if height is not None and height <= 0:
        raise ConversionError("Height must be greater than 0.")

    if width is None and height is None:
        return metadata.width, metadata.height
    if width is not None and height is not None:
        return width, height
    if width is not None:
        aspect = metadata.height / metadata.width if metadata.width else 1.0
        return width, max(1, int(round(width * aspect)))

    assert height is not None
    aspect = metadata.width / metadata.height if metadata.height else 1.0
    return max(1, int(round(height * aspect))), height


def sample_frame_numbers(
    metadata: AnimationMetadata, fps: int, speed: float
) -> list[float]:
    if fps <= 0:
        raise ConversionError("FPS must be greater than 0.")
    if speed <= 0:
        raise ConversionError("Speed must be greater than 0.")

    if metadata.duration_frames <= 0 or metadata.duration_seconds <= 0:
        return [metadata.in_point]

    output_duration = metadata.duration_seconds / speed
    frame_count = max(1, int(math.ceil(output_duration * fps)))
    sampled_frames: list[float] = []

    for index in range(frame_count):
        output_time = index / fps
        animation_time = min(output_time * speed, metadata.duration_seconds)
        frame_no = metadata.in_point + (animation_time * metadata.frame_rate)
        sampled_frames.append(min(frame_no, metadata.out_point))

    return sampled_frames


def render_png_sequence(
    animation,
    frame_numbers: Sequence[float],
    output_dir: Path,
    output_size: tuple[int, int],
    progress: ProgressCallback = noop_progress,
) -> list[Path]:
    Image = _import_pillow_image()
    PngRenderer, _, _, _ = _import_lottie_runtime()
    output_dir.mkdir(parents=True, exist_ok=True)
    frame_paths: list[Path] = []

    with PngRenderer(animation, 96) as renderer:
        for index, frame_no in enumerate(frame_numbers):
            buffer = io.BytesIO()
            renderer.serialize(frame_no, buffer)
            buffer.seek(0)

            with Image.open(buffer) as rendered:
                image = rendered.convert("RGBA")
                if image.size != output_size:
                    image = image.resize(output_size, Image.Resampling.LANCZOS)

                frame_path = output_dir / f"{index:05d}.png"
                image.save(frame_path, format="PNG")
                frame_paths.append(frame_path)

            if _should_report_frame(index + 1, len(frame_numbers)):
                progress(f"Rendered {index + 1}/{len(frame_numbers)} frames")

    return frame_paths


def convert_file(
    source: Path,
    destination: Path | None,
    options: ConvertOptions,
    progress: ProgressCallback = noop_progress,
) -> ConvertResult:
    source = source.expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(f"Source file does not exist: {source}")

    animation = load_animation(source, dotlottie_id=options.dotlottie_id)
    metadata = metadata_from_animation(source, animation)
    output_size = resolve_output_size(
        metadata, options.width, options.height, options.scale
    )
    output_path = resolve_output_path(source, destination, options.output_format)

    _validate_output_path(
        output_path, options.output_format, overwrite=options.overwrite
    )
    ensure_runtime_dependencies(options.output_format, progress=progress)

    progress(
        f"Loaded {source.name}: {metadata.width}x{metadata.height} @ {metadata.frame_rate:.3f} fps"
    )
    frame_numbers = sample_frame_numbers(metadata, options.fps, options.speed)

    if options.output_format == "pngs":
        output_path.mkdir(parents=True, exist_ok=True)
        if options.overwrite:
            _clear_png_sequence_dir(output_path)
        render_png_sequence(
            animation, frame_numbers, output_path, output_size, progress=progress
        )
        return ConvertResult(
            source=source,
            output=output_path,
            temp_dir=None,
            metadata=metadata,
            frame_count=len(frame_numbers),
            output_width=output_size[0],
            output_height=output_size[1],
        )

    if options.keep_temp:
        temp_dir = Path(tempfile.mkdtemp(prefix=f"lvc_{options.output_format}_"))
        should_cleanup = False
    else:
        temp_context = tempfile.TemporaryDirectory(
            prefix=f"lvc_{options.output_format}_"
        )
        temp_dir = Path(temp_context.name)
        should_cleanup = True

    try:
        progress(f"Rendering frame sequence to {temp_dir}")
        frame_paths = render_png_sequence(
            animation, frame_numbers, temp_dir, output_size, progress=progress
        )
        progress(f"Encoding {options.output_format} -> {output_path}")
        encode_output(options.output_format, frame_paths, output_path, options)

        return ConvertResult(
            source=source,
            output=output_path,
            temp_dir=None if should_cleanup else temp_dir,
            metadata=metadata,
            frame_count=len(frame_paths),
            output_width=output_size[0],
            output_height=output_size[1],
        )
    finally:
        if should_cleanup:
            temp_context.cleanup()


def export_dotlottie_file(
    source: Path,
    destination: Path | None,
    dotlottie_id: str | None,
    overwrite: bool,
) -> Path:
    _, export_dotlottie, _, _ = _import_lottie_runtime()
    source = source.expanduser().resolve()
    animation = load_animation(source, dotlottie_id=dotlottie_id)
    output = resolve_output_path(source, destination, "dotlottie")
    if output.exists() and not overwrite:
        raise ConversionError(f"Output file already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    export_dotlottie(animation, str(output))
    return output


def export_frame(
    source: Path,
    destination: Path,
    frame_no: float,
    width: int | None,
    height: int | None,
    scale: float | None,
    dotlottie_id: str | None = None,
) -> Path:
    Image = _import_pillow_image()
    PngRenderer, _, _, _ = _import_lottie_runtime()
    source = source.expanduser().resolve()
    destination = destination.expanduser().resolve()
    animation = load_animation(source, dotlottie_id=dotlottie_id)
    metadata = metadata_from_animation(source, animation)
    output_size = resolve_output_size(metadata, width, height, scale)

    destination.parent.mkdir(parents=True, exist_ok=True)
    with PngRenderer(animation, 96) as renderer:
        buffer = io.BytesIO()
        renderer.serialize(frame_no, buffer)
        buffer.seek(0)
        with Image.open(buffer) as rendered:
            image = rendered.convert("RGBA")
            if image.size != output_size:
                image = image.resize(output_size, Image.Resampling.LANCZOS)
            image.save(destination, format="PNG")

    return destination


def resolve_frame_argument(
    metadata: AnimationMetadata,
    frame_index: int | None,
    time_seconds: float | None,
) -> float:
    if frame_index is None and time_seconds is None:
        return metadata.in_point
    if frame_index is not None and time_seconds is not None:
        raise ConversionError("Use either --frame-index or --time, not both.")
    if frame_index is not None:
        return float(frame_index)
    assert time_seconds is not None
    if time_seconds < 0:
        raise ConversionError("Time must not be negative.")
    return min(
        metadata.in_point + (time_seconds * metadata.frame_rate), metadata.out_point
    )


def resolve_output_path(
    source: Path, destination: Path | None, output_format: str
) -> Path:
    extension_map = {
        "gif": ".gif",
        "webp": ".webp",
        "apng": ".apng",
        "mp4": ".mp4",
        "mkv": ".mkv",
        "avif": ".avif",
        "webm": ".webm",
        "dotlottie": ".lottie",
    }

    if destination is None:
        if output_format == "pngs":
            return source.with_name(f"{source.stem}_frames")
        return source.with_suffix(extension_map[output_format])

    destination = destination.expanduser()
    if output_format == "pngs":
        return destination.resolve()

    if destination.exists() and destination.is_dir():
        return (destination / f"{source.stem}{extension_map[output_format]}").resolve()

    if not destination.suffix:
        return destination.with_suffix(extension_map[output_format]).resolve()

    return destination.resolve()


def ensure_runtime_dependencies(
    output_format: OutputFormat, progress: ProgressCallback = noop_progress
) -> None:
    missing: list[str] = []

    if (
        output_format in {"mp4", "webm", "mkv", "avif", "apng"}
        and shutil.which("ffmpeg") is None
    ):
        missing.append("ffmpeg")

    if missing:
        raise ConversionError(
            f"Missing required external dependency: {', '.join(missing)}"
        )

    if output_format == "gif" and shutil.which("gifski") is None:
        progress("gifski not found; falling back to Pillow GIF encoding")


def encode_output(
    output_format: OutputFormat,
    frame_paths: Sequence[Path],
    output_path: Path,
    options: ConvertOptions,
) -> None:
    if output_format == "gif":
        if shutil.which("gifski") is not None:
            encode_gif_with_gifski(frame_paths, output_path, options)
        else:
            encode_gif_with_pillow(frame_paths, output_path, options)
        return

    if output_format == "webp":
        encode_webp_with_pillow(frame_paths, output_path, options)
        return

    if output_format == "apng":
        run_ffmpeg(
            frame_paths,
            output_path,
            [
                "-hide_banner",
                "-y",
                "-r",
                str(options.fps),
                "-i",
                "%05d.png",
                "-f",
                "apng",
                "-plays",
                "0",
            ],
        )
        return

    if output_format == "mp4":
        run_ffmpeg(
            frame_paths,
            output_path,
            [
                "-hide_banner",
                "-y",
                "-r",
                str(options.fps),
                "-i",
                "%05d.png",
                "-c:v",
                "libx264",
                "-crf",
                str(get_mp4_crf(options.quality)),
                "-preset",
                get_x264_preset(options.quality),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
            ],
        )
        return

    if output_format == "webm":
        run_ffmpeg(
            frame_paths,
            output_path,
            [
                "-hide_banner",
                "-y",
                "-r",
                str(options.fps),
                "-i",
                "%05d.png",
                "-c:v",
                "libvpx-vp9",
                "-crf",
                str(get_webm_crf(options.quality)),
                "-b:v",
                "0",
                "-cpu-used",
                str(get_webm_cpu_used(options.quality)),
                "-row-mt",
                "1",
                "-tile-columns",
                "2",
                "-tile-rows",
                "1",
                "-frame-parallel",
                "1",
                "-auto-alt-ref",
                "1",
                "-lag-in-frames",
                "25",
                "-pix_fmt",
                "yuv420p",
            ],
        )
        return

    if output_format == "mkv":
        args = [
            "-hide_banner",
            "-y",
            "-r",
            str(options.fps),
            "-i",
            "%05d.png",
            "-c:v",
            get_mkv_codec(options.quality),
            "-crf",
            str(get_mkv_crf(options.quality)),
            "-preset",
            get_mkv_preset(options.quality),
            "-pix_fmt",
            "yuv420p",
        ]
        if options.quality >= 80:
            args.extend(["-x265-params", "log-level=error"])
        if options.quality >= 70:
            args.extend(["-tune", "animation"])
        run_ffmpeg(frame_paths, output_path, args)
        return

    if output_format == "avif":
        encode_avif(frame_paths, output_path, options)
        return

    raise ConversionError(f"Unsupported output format: {output_format}")


def encode_gif_with_gifski(
    frame_paths: Sequence[Path], output_path: Path, options: ConvertOptions
) -> None:
    args = [
        "gifski",
        "--fps",
        str(min(options.fps, 100)),
        "--quality",
        str(max(1, min(100, options.quality))),
        "--output",
        str(output_path),
        str(frame_paths[0].parent / "*.png"),
    ]
    if options.quality < 70:
        args.insert(1, "--fast")
    run_command(args, cwd=frame_paths[0].parent)


def encode_gif_with_pillow(
    frame_paths: Sequence[Path], output_path: Path, options: ConvertOptions
) -> None:
    frames = _load_frames(frame_paths)
    duration = max(10, int(round((1000 / min(options.fps, 100)) / 10.0) * 10))
    frames[0].save(
        output_path,
        format="GIF",
        append_images=frames[1:],
        save_all=True,
        duration=duration,
        loop=0,
        disposal=2,
    )


def encode_webp_with_pillow(
    frame_paths: Sequence[Path], output_path: Path, options: ConvertOptions
) -> None:
    frames = _load_frames(frame_paths)
    duration = max(1, int(round(1000 / options.fps)))
    frames[0].save(
        output_path,
        format="WEBP",
        append_images=frames[1:],
        save_all=True,
        duration=duration,
        loop=0,
        background=(0, 0, 0, 0),
        quality=max(1, min(100, options.quality)),
        method=6 if options.quality >= 90 else 4 if options.quality >= 70 else 2,
        lossless=options.quality >= 95,
    )


def encode_avif(
    frame_paths: Sequence[Path], output_path: Path, options: ConvertOptions
) -> None:
    base_args = [
        "-hide_banner",
        "-y",
        "-r",
        str(options.fps),
        "-i",
        "%05d.png",
        "-color_range",
        "tv",
        "-pix_fmt:0",
        "yuv420p",
        "-pix_fmt:1",
        "gray8",
        "-filter_complex",
        "[0:v]format=pix_fmts=yuva444p[main];[main]split[main][alpha];[alpha]alphaextract[alpha]",
        "-map",
        "[main]:v",
        "-map",
        "[alpha]:v",
        "-an",
        "-c:v",
        "libaom-av1",
        "-cpu-used",
        str(get_avif_cpu_used(options.quality)),
        "-crf",
        str(get_avif_crf(options.quality)),
        "-crf:1",
        str(min(get_avif_crf(options.quality) + 20, 63)),
    ]

    if options.quality >= 80:
        base_args.extend(
            ["-aom-params", "enable-chroma-deltaq=1:enable-qm=1:qm-min=0:qm-max=15"]
        )
    elif options.quality >= 60:
        base_args.extend(["-aom-params", "enable-chroma-deltaq=1"])
    elif options.quality < 40:
        base_args.extend(["-aom-params", "enable-cdef=0:enable-restoration=0"])

    if options.quality >= 70:
        base_args.extend(["-tune", "psnr"])

    null_sink = "NUL" if os.name == "nt" else "/dev/null"
    run_ffmpeg(
        frame_paths, output_path, [*base_args, "-pass", "1", "-f", "null", null_sink]
    )
    run_ffmpeg(frame_paths, output_path, [*base_args, "-pass", "2"])


def run_ffmpeg(frame_paths: Sequence[Path], output_path: Path, args: list[str]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", *args]
    if not _is_ffmpeg_null_pass(args):
        command.append(str(output_path))
    run_command(command, cwd=frame_paths[0].parent)


def run_command(command: list[str], cwd: Path) -> None:
    completed = subprocess.run(
        command,
        cwd=cwd,
        text=True,
        capture_output=True,
    )
    if completed.returncode == 0:
        return

    stderr = completed.stderr.strip()
    stdout = completed.stdout.strip()
    details = stderr or stdout or "no additional output"
    raise ConversionError(f"Command failed ({' '.join(command[:2])}): {details}")


def get_mp4_crf(quality: int) -> int:
    quality = max(1, min(100, quality))
    return int(round(51 - (quality / 100.0 * 51)))


def get_x264_preset(quality: int) -> str:
    if quality >= 90:
        return "veryslow"
    if quality >= 80:
        return "slow"
    if quality >= 60:
        return "medium"
    if quality >= 40:
        return "fast"
    return "veryfast"


def get_webm_crf(quality: int) -> int:
    if quality >= 95:
        return 15
    if quality >= 90:
        return 20
    if quality >= 80:
        return 25
    if quality >= 70:
        return 30
    if quality >= 60:
        return 35
    if quality >= 50:
        return 40
    if quality >= 40:
        return 45
    if quality >= 30:
        return 50
    return 55


def get_webm_cpu_used(quality: int) -> int:
    if quality >= 90:
        return 0
    if quality >= 80:
        return 1
    if quality >= 70:
        return 2
    if quality >= 60:
        return 3
    if quality >= 50:
        return 4
    if quality >= 40:
        return 5
    if quality >= 30:
        return 6
    return 8


def get_mkv_codec(quality: int) -> str:
    return "libx265" if quality >= 80 else "libx264"


def get_mkv_crf(quality: int) -> int:
    if quality >= 95:
        return 18
    if quality >= 90:
        return 20
    if quality >= 80:
        return 23
    if quality >= 70:
        return 26
    if quality >= 60:
        return 28
    if quality >= 50:
        return 30
    if quality >= 40:
        return 32
    if quality >= 30:
        return 35
    return 40


def get_mkv_preset(quality: int) -> str:
    if quality >= 90:
        return "veryslow"
    if quality >= 80:
        return "slow"
    if quality >= 60:
        return "medium"
    if quality >= 40:
        return "fast"
    if quality >= 20:
        return "faster"
    return "veryfast"


def get_avif_crf(quality: int) -> int:
    if quality >= 95:
        return 15
    if quality >= 90:
        return 18
    if quality >= 80:
        return 22
    if quality >= 70:
        return 26
    if quality >= 60:
        return 30
    if quality >= 50:
        return 34
    if quality >= 40:
        return 38
    if quality >= 30:
        return 42
    return 46


def get_avif_cpu_used(quality: int) -> int:
    if quality >= 90:
        return 2
    if quality >= 80:
        return 3
    if quality >= 70:
        return 4
    if quality >= 60:
        return 5
    if quality >= 50:
        return 6
    if quality >= 40:
        return 7
    return 8


def format_result_as_dict(result: ConvertResult) -> dict[str, object]:
    return {
        "source": str(result.source),
        "output": str(result.output),
        "temp_dir": str(result.temp_dir) if result.temp_dir else None,
        "frame_count": result.frame_count,
        "output_width": result.output_width,
        "output_height": result.output_height,
        "metadata": metadata_to_dict(result.metadata),
    }


def format_json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _load_frames(frame_paths: Sequence[Path]) -> list[Image.Image]:
    Image = _import_pillow_image()
    frames: list[Image.Image] = []
    for frame_path in frame_paths:
        with Image.open(frame_path) as image:
            frames.append(image.convert("RGBA"))
    return frames


def _should_report_frame(current: int, total: int) -> bool:
    return current == total or current == 1 or current % 10 == 0


def _clear_png_sequence_dir(output_dir: Path) -> None:
    for child in output_dir.iterdir():
        if child.is_file() and child.suffix.lower() == ".png":
            child.unlink()


def _validate_output_path(
    output_path: Path, output_format: OutputFormat, overwrite: bool
) -> None:
    if output_format == "pngs":
        if output_path.exists() and output_path.is_file():
            raise ConversionError(
                f"Output path must be a directory for pngs output: {output_path}"
            )
        if output_path.exists() and any(output_path.iterdir()) and not overwrite:
            raise ConversionError(
                f"Output directory already exists and is not empty: {output_path}"
            )
        return

    if output_path.exists() and output_path.is_dir():
        raise ConversionError(
            f"Output path points to a directory, not a file: {output_path}"
        )
    if output_path.exists() and not overwrite:
        raise ConversionError(f"Output file already exists: {output_path}")


def _is_ffmpeg_null_pass(args: Sequence[str]) -> bool:
    if "-pass" not in args:
        return False
    try:
        pass_value = args[args.index("-pass") + 1]
    except IndexError:
        return False
    return str(pass_value) == "1" and "-f" in args and "null" in args


def _import_pillow_image():
    try:
        from PIL import Image
    except ImportError as exc:
        raise ConversionError("Missing python package: Pillow") from exc
    return Image


def _import_lottie_runtime():
    try:
        from lottie.exporters.cairo import PngRenderer
        from lottie.exporters.dot_lottie import export_dotlottie
        from lottie.importers.dot_lottie import import_dotlottie
        from lottie.parsers.tgs import parse_tgs
    except ImportError as exc:
        raise ConversionError("Missing python package: lottie") from exc

    return PngRenderer, export_dotlottie, import_dotlottie, parse_tgs
