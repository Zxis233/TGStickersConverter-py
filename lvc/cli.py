from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from .core import (
    ConversionError,
    convert_file,
    export_dotlottie_file,
    export_frame,
    format_json,
    format_result_as_dict,
    metadata_to_dict,
    probe_animation,
    resolve_frame_argument,
)
from .downloads import (
    DownloadError,
    download_discord_pack,
    download_telegram_pack,
    list_discord_packs,
)
from .models import ConvertOptions, SUPPORTED_INPUT_SUFFIXES, SUPPORTED_OUTPUT_FORMATS


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not getattr(args, "command", None):
        parser.print_help()
        return 1

    try:
        return args.handler(args)
    except (ConversionError, DownloadError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lvc",
        description="Pure CLI converter for TGS/Lottie assets built on python-lottie.",
    )
    subparsers = parser.add_subparsers(dest="command")

    add_probe_parser(subparsers)
    add_convert_parser(subparsers)
    add_batch_parser(subparsers)
    add_frame_parser(subparsers)
    add_dotlottie_parser(subparsers)
    add_doctor_parser(subparsers)
    add_telegram_parser(subparsers)
    add_discord_list_parser(subparsers)
    add_discord_download_parser(subparsers)

    return parser


def add_common_animation_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dotlottie-id", help="Animation id inside a .lottie archive.")


def add_common_convert_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-f",
        "--format",
        choices=SUPPORTED_OUTPUT_FORMATS,
        required=True,
        help="Target output format.",
    )
    parser.add_argument("--fps", type=int, default=60, help="Target output FPS.")
    parser.add_argument(
        "--speed", type=float, default=1.0, help="Playback speed multiplier."
    )
    parser.add_argument(
        "--quality", type=int, default=100, help="Quality hint from 1 to 100."
    )
    parser.add_argument("--width", type=int, default=512, help="Output width.")
    parser.add_argument("--height", type=int, default=None, help="Output height.")
    parser.add_argument(
        "--scale", type=float, help="Scale factor applied to intrinsic size."
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="Overwrite an existing output path."
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="Keep the rendered PNG sequence directory.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    parser.add_argument(
        "--quiet", action="store_true", help="Suppress progress output."
    )
    add_common_animation_args(parser)


def add_probe_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("probe", help="Inspect animation metadata.")
    parser.add_argument("input", type=Path, help="Input .tgs, .json, or .lottie file.")
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    add_common_animation_args(parser)
    parser.set_defaults(handler=handle_probe)


def add_convert_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser("convert", help="Convert a single animation file.")
    parser.add_argument("input", type=Path, help="Input .tgs, .json, or .lottie file.")
    parser.add_argument(
        "-o", "--output", type=Path, help="Output file path or output directory."
    )
    add_common_convert_args(parser)
    parser.set_defaults(handler=handle_convert)


def add_batch_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "batch", help="Convert every supported file in a directory."
    )
    parser.add_argument(
        "input_dir",
        type=Path,
        help="Directory containing .tgs, .json, or .lottie files.",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        help="Output directory. Defaults to the input directory.",
    )
    parser.add_argument(
        "--jobs", type=int, default=4, help="Concurrent conversion workers."
    )
    parser.add_argument(
        "--recursive", action="store_true", help="Scan subdirectories recursively."
    )
    add_common_convert_args(parser)
    parser.set_defaults(handler=handle_batch)


def add_frame_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "frame", help="Export a single animation frame to PNG."
    )
    parser.add_argument("input", type=Path, help="Input .tgs, .json, or .lottie file.")
    parser.add_argument(
        "-o", "--output", type=Path, required=True, help="Output PNG path."
    )
    parser.add_argument(
        "--frame-index", type=int, help="Absolute frame index inside the animation."
    )
    parser.add_argument("--time", type=float, help="Animation time in seconds.")
    parser.add_argument("--width", type=int, help="Output width.")
    parser.add_argument("--height", type=int, help="Output height.")
    parser.add_argument(
        "--scale", type=float, help="Scale factor applied to intrinsic size."
    )
    add_common_animation_args(parser)
    parser.set_defaults(handler=handle_frame)


def add_dotlottie_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "dotlottie", help="Wrap an input animation into a .lottie archive."
    )
    parser.add_argument("input", type=Path, help="Input .tgs, .json, or .lottie file.")
    parser.add_argument("-o", "--output", type=Path, help="Target .lottie path.")
    parser.add_argument(
        "--overwrite", action="store_true", help="Overwrite an existing output path."
    )
    add_common_animation_args(parser)
    parser.set_defaults(handler=handle_dotlottie)


def add_doctor_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "doctor", help="Check runtime dependencies and supported formats."
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    parser.set_defaults(handler=handle_doctor)


def add_telegram_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "telegram-download", help="Download a Telegram sticker or emoji pack."
    )
    parser.add_argument("sticker_set", help="Sticker pack URL or raw pack name.")
    parser.add_argument("--token", required=True, help="Telegram Bot API token.")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("telegram_downloads"),
        help="Destination directory.",
    )
    parser.add_argument("--proxy", help="HTTP/HTTPS proxy URL.")
    parser.add_argument(
        "--jobs", type=int, default=4, help="Concurrent metadata/download workers."
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    parser.set_defaults(handler=handle_telegram_download)


def add_discord_list_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "discord-list", help="List Discord sticker packs that contain Lottie stickers."
    )
    parser.add_argument("--locale", default="en-US", help="Discord API locale.")
    parser.add_argument("--proxy", help="HTTP/HTTPS proxy URL.")
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    parser.set_defaults(handler=handle_discord_list)


def add_discord_download_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = subparsers.add_parser(
        "discord-download",
        help="Download one Discord sticker pack as Lottie JSON files.",
    )
    parser.add_argument("pack", help="Discord sticker pack id or exact pack name.")
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("discord_downloads"),
        help="Destination directory.",
    )
    parser.add_argument("--locale", default="en-US", help="Discord API locale.")
    parser.add_argument("--proxy", help="HTTP/HTTPS proxy URL.")
    parser.add_argument(
        "--jobs", type=int, default=4, help="Concurrent download workers."
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
    parser.set_defaults(handler=handle_discord_download)


def handle_probe(args: argparse.Namespace) -> int:
    metadata = probe_animation(args.input, dotlottie_id=args.dotlottie_id)
    payload = metadata_to_dict(metadata)
    if args.json:
        print(format_json(payload))
        return 0

    print(f"source: {payload['source']}")
    print(f"name: {payload['name']}")
    print(f"format: {payload['input_format']}")
    print(f"size: {payload['width']}x{payload['height']}")
    print(f"frame_rate: {payload['frame_rate']}")
    print(f"in_point: {payload['in_point']}")
    print(f"out_point: {payload['out_point']}")
    print(f"duration_frames: {payload['duration_frames']}")
    print(f"duration_seconds: {payload['duration_seconds']}")
    return 0


def handle_convert(args: argparse.Namespace) -> int:
    options = options_from_args(args)
    reporter = make_reporter(args.quiet)
    result = convert_file(args.input, args.output, options, progress=reporter)
    if args.json:
        print(format_json(format_result_as_dict(result)))
        return 0

    print(f"converted: {result.source} -> {result.output}")
    print(f"frames: {result.frame_count}")
    print(f"size: {result.output_width}x{result.output_height}")
    if result.temp_dir:
        print(f"temp_dir: {result.temp_dir}")
    return 0


def handle_batch(args: argparse.Namespace) -> int:
    input_dir = args.input_dir.expanduser().resolve()
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")

    output_dir = (
        args.output_dir.expanduser().resolve() if args.output_dir else input_dir
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    pattern = "**/*" if args.recursive else "*"
    sources = sorted(
        path
        for path in input_dir.glob(pattern)
        if path.is_file() and path.suffix.lower() in SUPPORTED_INPUT_SUFFIXES
    )
    if not sources:
        raise ConversionError(f"No supported input files found in {input_dir}")

    reporter = make_reporter(args.quiet)
    reporter(f"Found {len(sources)} input files")
    options = options_from_args(args)
    results: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as executor:
        future_map = {
            executor.submit(
                convert_file,
                source,
                output_dir,
                options,
                prefixed_reporter(reporter, source.name),
            ): source
            for source in sources
        }
        for future in as_completed(future_map):
            source = future_map[future]
            try:
                result = future.result()
                results.append(
                    {
                        "source": str(source),
                        "output": str(result.output),
                        "status": "ok",
                    }
                )
            except Exception as exc:
                results.append(
                    {"source": str(source), "status": "error", "error": str(exc)}
                )

    success_count = sum(1 for item in results if item["status"] == "ok")
    failure_count = len(results) - success_count

    if args.json:
        print(
            format_json(
                {
                    "input_dir": str(input_dir),
                    "output_dir": str(output_dir),
                    "success_count": success_count,
                    "failure_count": failure_count,
                    "results": results,
                }
            )
        )
        return 0 if failure_count == 0 else 1

    print(f"batch complete: {success_count} succeeded, {failure_count} failed")
    if failure_count:
        for item in results:
            if item["status"] == "error":
                print(f"failed: {item['source']} -> {item['error']}", file=sys.stderr)
    return 0 if failure_count == 0 else 1


def handle_frame(args: argparse.Namespace) -> int:
    metadata = probe_animation(args.input, dotlottie_id=args.dotlottie_id)
    frame_no = resolve_frame_argument(metadata, args.frame_index, args.time)
    output = export_frame(
        args.input,
        args.output,
        frame_no=frame_no,
        width=args.width,
        height=args.height,
        scale=args.scale,
        dotlottie_id=args.dotlottie_id,
    )
    print(output)
    return 0


def handle_dotlottie(args: argparse.Namespace) -> int:
    output = export_dotlottie_file(
        args.input,
        args.output,
        dotlottie_id=args.dotlottie_id,
        overwrite=args.overwrite,
    )
    print(output)
    return 0


def handle_doctor(args: argparse.Namespace) -> int:
    import importlib.util
    import shutil

    status = {
        "python_modules": {
            "lottie": importlib.util.find_spec("lottie") is not None,
            "PIL": importlib.util.find_spec("PIL") is not None,
            "httpx": importlib.util.find_spec("httpx") is not None,
        },
        "executables": {
            "ffmpeg": shutil.which("ffmpeg"),
            "gifski": shutil.which("gifski"),
        },
        "formats": {
            "inputs": sorted(suffix.lstrip(".") for suffix in SUPPORTED_INPUT_SUFFIXES),
            "outputs": list(SUPPORTED_OUTPUT_FORMATS),
        },
    }

    if args.json:
        print(format_json(status))
        return 0

    print(json.dumps(status, ensure_ascii=False, indent=2))
    return 0


def handle_telegram_download(args: argparse.Namespace) -> int:
    reporter = make_reporter(False)
    paths = download_telegram_pack(
        args.sticker_set,
        token=args.token,
        output_dir=args.output_dir,
        proxy=args.proxy,
        jobs=args.jobs,
        progress=reporter,
    )
    payload = {
        "output_dir": str(args.output_dir.expanduser().resolve()),
        "files": [str(path) for path in paths],
    }
    if args.json:
        print(format_json(payload))
    else:
        print(f"downloaded {len(paths)} files into {payload['output_dir']}")
    return 0


def handle_discord_list(args: argparse.Namespace) -> int:
    packs = list_discord_packs(locale=args.locale, proxy=args.proxy)
    if args.json:
        print(format_json(packs))
        return 0

    for pack in packs:
        print(f"{pack['id']}\t{pack['name']}\t{pack['sticker_count']}")
    return 0


def handle_discord_download(args: argparse.Namespace) -> int:
    reporter = make_reporter(False)
    paths = download_discord_pack(
        args.pack,
        output_dir=args.output_dir,
        locale=args.locale,
        proxy=args.proxy,
        jobs=args.jobs,
        progress=reporter,
    )
    payload = {
        "output_dir": str(args.output_dir.expanduser().resolve()),
        "files": [str(path) for path in paths],
    }
    if args.json:
        print(format_json(payload))
    else:
        print(f"downloaded {len(paths)} files into {payload['output_dir']}")
    return 0


def options_from_args(args: argparse.Namespace) -> ConvertOptions:
    return ConvertOptions(
        output_format=args.format,
        fps=args.fps,
        speed=args.speed,
        quality=args.quality,
        width=args.width,
        height=args.height,
        scale=args.scale,
        overwrite=args.overwrite,
        keep_temp=args.keep_temp,
        dotlottie_id=args.dotlottie_id,
    )


def make_reporter(quiet: bool):
    if quiet:
        return lambda _: None

    def reporter(message: str) -> None:
        print(message, file=sys.stderr)

    return reporter


def prefixed_reporter(reporter, prefix: str):
    def inner(message: str) -> None:
        reporter(f"[{prefix}] {message}")

    return inner
